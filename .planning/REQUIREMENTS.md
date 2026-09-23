# Requirements: Autonomous Multi-Brand Media System

**Defined:** 2026-08-24
**Core Value:** The system produces honest, evidence-gated learning about what actually works for
each brand, and acts on it.

**Source of truth:** `MEDIA_SYSTEM_BRIEF.md` (repo root). Seed requirements REQ-001…REQ-012 are
verbatim from `GSD_KICKOFF.md` §5. REQ-013 onward are derived from the brief as instructed by
`GSD_KICKOFF.md` §2 step 2 ("add more from the brief as you find them").

**Evidence-tag discipline.** Claims below carry the brief's tags: `[V]` verified against a primary
source, `[E]` evidenced by a disclosed-methodology study, `[M]` mixed consensus with no primary
confirmation, `[F]` folklore. `[V]`/`[E]` become hard rules. `[M]` become priors the system tests
and must be stored as posteriors with intervals, never as facts. `[F]` is excluded entirely — not
encoded as a weak rule, not as a prior, not at all. Preserve these tags when a requirement flows
into a plan, an agent prompt, or a code comment.

---

## v1 Requirements

**Checkbox meanings.** These are load-bearing and were not written down until 2026-09-08
(06-VERIFICATION NF-3), which is how six requirements came to carry `[x]` against status rows
saying *Partial*:

- `[x]` — **met.** Every clause of the requirement's own Verification text holds on a production
  path. A milestone audit may read this as done.

- `[~]` — **partial.** The mechanism exists and is tested, and at least one clause does not hold in
  production — most often because a governance key is null and the path refuses rather than answers.
  A refusal is the safe direction and it is **not** the requirement met.

- `[ ]` — **not started, or built and unsealed.**

The status column of the traceability table is the detail; where the two disagree, **the table is
right and the checkbox is the bug**.

### Core Invariants (REQ-001 … REQ-012)

These twelve are not preferences. They are what keeps this system from being dangerous or
self-deluding. Each gets automated verification under the nyquist gate, and each must be traceable
into a plan's `must_haves`.

- [x] **REQ-001**: Idempotent publishing. Content gets a UUID at creation. The publish tool checks
  `publications` for `(content_id, channel)` before any platform API call, and that check lives in
  a `PreToolUse` hook, not a prompt. Outbox pattern: intent-to-publish written in the same
  transaction as approval. Double-posting must be structurally impossible.
  **Verification:** a test that simulates a crash between the platform API call and the local record
  write, reruns the publisher, and asserts exactly one platform post exists. `publications.idempotency_key`
  carries a UNIQUE constraint and the test asserts the second insert raises.

- [x] **REQ-002**: AI disclosure always set. Every published item sets the platform's AI-disclosure
  flag — on TikTok this is the boolean `is_aigc` inside `post_info` (pinned by SPIKE-002) — and
  carries C2PA metadata embedded at generation. Never build logic that hides or minimizes
  AI use. Non-disclosure is the only documented distribution penalty in this space — TikTok's first
  violation adds the label plus a reported 48-hour distribution reduction, escalating on repeat
  (Brief §A1) `[E]`.
  **Verification:** publish-path test asserts the disclosure field is present and true in every
  outbound platform payload for all three platforms; a generation test asserts C2PA/IPTC metadata
  survives the compositing and encoding steps into the final artifact. A negative test asserts the
  publish hook rejects a payload with the flag absent or false.

- [x] **REQ-003**: No automated outbound engagement. Replies to comments on our own posts are
  permitted. Automated liking, following, or comment-spraying is an explicit, enforced platform
  violation with a documented enforcement ladder on TikTok `[V]`. Do not build it, ever, even if
  asked in a later session.
  **Verification:** a static test asserts no platform client module exposes a like, follow, or
  outbound-comment method; the Community Manager's `AgentDefinition` tool allowlist is asserted to
  contain reply tools only. This test is a permanent tripwire, not a one-time check.

- [x] **REQ-004**: Maturation window enforced. No post is scored, compared, or acted on before its
  window closes — 10 days TikTok, 3 days Instagram `[E]`. Earlier readings may trigger a safety
  pull, never a strategy change.
  **Verification:** scoring function raises (or returns a `provisional` sentinel that no strategy
  path accepts) when called on a publication whose age is below its platform's window. Test asserts
  a day-2 TikTok post cannot reach `post_scores`, and that a safety pull on the same post succeeds.

- [~] **REQ-005**: Evidence threshold before strategy change. ~20–30 observations of the relevant
  attribute, computed from that attribute's own observed variance rather than hardcoded. A single
  bad post never triggers a rewrite.
  **`[~]` not `[x]` since 2026-09-08 (06-VERIFICATION NF-3):** the mechanism is complete and
  mutation-proven; the requirement is not met, because `evidence_thresholds` is `{}` on disk and the
  production path raises `EvidencePrecisionNotSet`. The rule refuses rather than answers. See the
  status table.
  **Verification:** test feeds n below threshold and asserts no strategy transition fires; feeds n
  above threshold with a real effect and asserts it does. A second test asserts the threshold is
  derived from observed variance, not read from a constant.

- [~] **REQ-006**: Learnings are posteriors, not claims. Every playbook entry stores a posterior
  probability, credible interval and n. Below ~80% posterior it is a hypothesis under test, not a
  rule in force. No code path may read a playbook entry as a boolean.
  **`[~]` not `[x]` since 2026-09-08 (06-VERIFICATION NF-3):** three clauses fail, not one.
  `playbook_rule_threshold` is null, so `PlaybookEntry.is_a_rule_in_force` raises rather than
  answering — the ~80% line is refused, not implemented — and nothing writes `validated`. The
  Verification text below requires `playbook.posterior_prob`, `ci_low` and `ci_high` to be NOT NULL
  and **all three are still nullable in the production schema.** And "surfaced to agent context
  labelled as a hypothesis" is served by `render_for_agent_context`, which has zero production
  callers. See the status table.
  **Verification:** `playbook` schema requires `posterior_prob`, `ci_low`, `ci_high`, `n_obs` as
  NOT NULL; the retrieval API returns a typed object with no truthiness shortcut, and a test asserts
  a 0.62-posterior entry is surfaced to agent context labelled as a hypothesis, not as a rule.

- [x] **REQ-007**: Agents never grade themselves. Growth & Analytics scores every post and every
  agent. Self-assessment never triggers a change; measured external KPIs do. Reflection explains
  why, after the data already said what.
  **Verification:** test asserts no `AgentDefinition` other than Growth & Analytics has write access
  to `agent_scorecards` or `post_scores`, and that Growth cannot write its own scorecard row through
  the same path it writes others'.

- [x] **REQ-008**: Invariants file is read-only to agents. `config/invariants.yaml` holds brand
  voice, legal constraints, KPI formula structure, evidence thresholds, exploration floor and spend
  cap. Enforced in tool permissions. If an agent can write to it, the governance model is decorative.
  **WHICH AGENTS — amended 2026-09-08 (06-SECURITY).** "Agents" was written meaning *the pipeline's
  runtime agents*, and read as universal. There are two populations and both are now named:

  1. **The agents this system runs.** Enforced two layers deep, in code: a `PreToolUse` hook with
     path canonicalisation, plus `build_agent_options._validate_extra`, which refuses every
     write-capable tool and any allowlist entry containing `invariants`.

  2. **The build harness** — Claude Code sessions developing this repo, whose permissions come from
     `.claude/settings.json`. This population had NO rule at all until Phase 6, when a fix pass
     edited the file (a comment correcting σ→MAD) and flagged it rather than doing it silently. It
     then carried `permissions.deny` for Edit/Write/MultiEdit/NotebookEdit on the path — **removed
     2026-09-23, see the amendment below.**

  The gap was never a broken control; it was a headline sentence broader than the enforcement
  beneath it, and Phase 6 was the first phase where an agent walked the uncovered path.

  **AMENDED 2026-09-23 — population 2 may write the file; population 1 still may not.** Operator:
  "i want to give you access to config/invariants.yaml so i dont have to keep editing it, please
  change req-008 accordingly." The two populations carry different risk and the single rule was
  charging both at the higher rate. A build-harness session is *supervised* — every edit lands in a
  diff a human reads before it is committed — and the friction was real: the operator hand-edited
  YAML to flip cadence flags, and four governance changes ran in production for a week with no
  commit behind them because nothing in the session could touch the file.

  **The permission WAS the control, so the control moved rather than vanished.**
  `tests/test_governance_baseline.py` pins every breaker value — `spend_cap_usd` and its window,
  `playbook_rule_threshold` (REQ-006's 0.80 posterior bar), `evidence_thresholds`,
  `exploration_floor` (REQ-012, and a compliance control), the correlation ceiling, shrinkage,
  step-change sensitivity, the competitor priors, `persona_tuning_requires_calibration`. Changing
  one is fine; changing one *silently* is not — the suite goes red and names the value, and the
  baseline must be updated in the same commit. **Cadence flags are deliberately NOT pinned**
  (`*_trigger_enabled`, the vendor credit floor): they are operational switches, reversible by
  flipping them back, and pinning them would recreate the friction this removed.

  **Population 1 is unchanged and this is the point.** The invariant was written about unattended
  agents on a schedule, and the maintainer agent makes that concrete: `spend.refused` is one of the
  health findings it reads, and the shortest way to make that finding go away is to raise the cap.
  That path stays closed two layers deep in code.

  **Verification:** a test drives an agent-context write attempt against the path and asserts denial
  at the hook layer (not by the agent declining); the path is asserted absent from every agent's
  write allowlist, including glob expansions. `.claude/settings.json` is asserted to carry **no**
  deny rule for the path (so a stale one cannot silently re-break the harness), the runtime guard is
  asserted still to name the file, and each pinned governance value has its own test so a red suite
  names the value that moved rather than saying "the invariants changed".

- [x] **REQ-009**: Spend capped in code. Every LLM and generation call writes to `cost_ledger`
  tagged by asset and agent role. A guard function checks the rolling sum before launching any stage
  and refuses past the cap. Plus `max_budget_usd` per query and caps on
  `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH` and `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS`.
  **Verification:** test seeds `cost_ledger` above the cap and asserts the next stage launch is
  refused; asserts every SDK query carries `max_budget_usd`; asserts both env caps are set at
  process start. Anthropic's own production system saw agents spawn 50+ subagents for simple
  queries, so these caps are required config, not hardening.
  **Status after 03-01:** the guard and both env caps are done (Phase 01), and Phase 03's
  generation call sites now carry their own ledger proof -- `tests/test_generation_cost_ledger.py`
  asserts the row is written BEFORE the platform call (mutation-verified: moving the write after
  `submit` fails that test while every presence-only assertion stays green) and that an over-cap
  ledger refuses before any subprocess runs. Still open: Phase 05's call sites do not exist yet,
  and this requirement fails OPEN on any call site that never writes a row -- which is why each
  spending phase must carry its own proof rather than inheriting this one.

- [x] **REQ-010**: Unattended permission discipline. `dontAsk` mode with explicit allowlists. Never
  `default` — a headless agent stalls forever waiting for a callback nobody answers. Never
  `bypassPermissions` for anything with external side effects. Publish, spend and delete are
  hook-gated, not allowlisted.
  **Verification:** static test asserts no query in the codebase uses `default` or
  `bypassPermissions`; asserts publish/spend/delete tools appear in `PreToolUse` hook registration
  and are absent from every allowlist (allowlisted tools skip the permission callback entirely,
  which would bypass the gate).

- [x] **REQ-011**: Falsifiable strategy. A strategy object with no disconfirmable, KPI-tied,
  time-bounded hypothesis fails schema validation. This is the structural defense against
  generating plausible strategy prose forever (Brief §B2). A 2026 HBR-covered study found LLMs
  produce "trendslop" — polished, authoritative, interchangeable strategy advice — when asked for
  strategy; if a strategy contains no disconfirmable claim, Stage 6 has nothing to test.
  **Verification:** Pydantic model rejects a strategy whose `hypotheses_json` is empty or whose
  entries lack a target KPI, a threshold, and an evaluation window. Test asserts a narrative-only
  strategy fails validation rather than failing review.

- [ ] **REQ-012**: Exploration floor as calendar quota. 15–25% of weekly posts use attribute
  combinations the model is not confident about, allocated as explicit calendar slots — not left to
  sampling-algorithm discretion that can be quietly starved as confidence grows. Diversity entropy
  tracked with a floor that triggers novelty injection. This is also a compliance control: template
  convergence is what Instagram's originality push actually targets (Brief §A1) `[E]`.
  **Verification:** test asserts the operator's `exploration_floor` sits within the 15–25% band and
  that each generated week reserves `is_exploration=true` slots at or above it; a second test drives
  the bandit to high confidence and asserts the quota still holds. **Amended 2026-09-06** — this
  previously asserted the resulting SHARE fell in the band, which no implementation can satisfy: at
  1, 2, 3 and 7 slots no integer count lands inside [0.15, 0.25], and at 6 the only in-band count is
  under the floor. The band bounds the floor input; `exploration_share()` records what was produced
  and `share_above_band` flags a week over the top, so an over-quota week is visible rather than
  silently compliant. The agent team chooses `posts_per_week`, so
  `minimum_slots_for_in_band_share()` gives it the volumes where share and band agree. Entropy floor test asserts novelty injection fires when format/topic/hook entropy over
  the trailing 30 days drops below the floor.

### Reliability and Operations

- [ ] **REQ-013**: Identity isolation between research and publishing. The scraping identity
  (dedicated browser profile, own cookie jar, storage and fingerprint, routed exclusively through a
  residential proxy pool, never logged into any business account) and the publishing identity
  (official API, OAuth, server-to-server, no browser surface) must never share an egress IP or a
  session. Platforms build IP-clustering signals that assume same IP means same operator and can
  quarantine everything on a flagged IP (Brief §A2). Datacenter proxies are blocked near-instantly
  by both platforms' IP-quality scoring. The home IP is acceptable for the publishing side.
  **Verification:** test asserts the scraper worker's egress IP differs from the publisher's on a
  live check; asserts the scraper's browser profile directory contains no credential for any
  business account; asserts the scraper process holds no publishing token in its environment.

  > **PARTIAL after 04-03 — read this before checking the box.** The three clauses above are not
  > equally buildable, and the split is exactly what a purchase gates. Clauses 2 and 3 are PROVEN
  > (`tests/test_research_identity.py`, `tests/test_worker_launch.py`). Clause 1 requires a
  > residential proxy with an egress IP divergent from the home IP, and no such subscription
  > exists — so there is nothing to measure, and nothing is pretended.
  >
  > What ships instead is a fail-closed harness, mirroring `db/spend_guard.py::check_credit_floor`:
  > `research.identity.check_egress_isolation` returns a proof object only when BOTH addresses were
  > actually read and differ. Every other outcome raises. "Could not measure" raises
  > `EgressIsolationUnverifiable` with the unmeasured address left `None` — deliberately not zero
  > and not `""`, because a zero reads as a measurement and this is the absence of one.
  > "Measured, and identical" raises a plain `IdentityIsolationViolation`, because it needs a
  > different operator response. And no-proxy-configured makes `worker_scraper/proxy.py` refuse to
  > open a browser session at all, so unproxied platform scraping is structurally impossible rather
  > than discouraged.
  >
  > The live divergence test exists, is marked `slow`, and SKIPS with
  > `research.identity.NO_PROXY_SKIP_REASON` — which names `research_proxy_url`, the secrets entry
  > that turns it into a live assertion with no code change. `python -m ops.store_secret --list`
  > reports the machine incomplete until then, which is the true state. **This box is checked when
  > that skip becomes a pass, and not before.**
  >
  > **Amended after the 04 security audit (2026-09-05) — two of the three clauses were harnesses
  > without production callers, which is not the same thing as a control.** Both are now wired, and
  > the wiring is the change; nothing below is a new claim about what has been measured.
  >
  > * *Clause 1.* `check_egress_isolation` was called only from tests. What enforced the clause in
  >   the run path was `worker_scraper/proxy.py::browser_proxy_for`, which refuses when **a proxy is
  >   not configured** — a different property from **the egress diverges**. On the day a proxy is
  >   bought, `browser_proxy_for` would have started returning a URL, sessions would have opened,
  >   and nothing would ever have compared two addresses. `orchestrator/stages/research_stage.py::run_scrape`
  >   now calls the harness behind the proxy branch, before any fetch, with the live probes in
  >   `research/egress.py`. So the purchase activates a **measurement**, not merely a permission.
  >   The fail-closed semantics are unchanged: unverifiable refuses, the unmeasured leg stays
  >   `None`, and a measured shared address refuses *and* pages.
  > * *Clause 2.* `assert_profile_has_no_business_credential` likewise had no caller outside its
  >   tests, and `publishing_identifiers()`'s docstring described a job-spec field that
  >   `_build_spec` never set. The scan now runs in `worker_scraper/profile.py::throwaway_profile`'s
  >   exit path, before the deletion, against identifiers carried in the spec (T-04-12's second
  >   clause, which the register listed as mitigated).
  >
  > **This does not move the box, and clause 1 is still UNMEASURED.** No residential proxy exists,
  > so `run_scrape` reaches the check only in tests with an injected probe. What changed is that the
  > refusal is now on the production path instead of beside it.

- [x] **REQ-014**: Crash-resume state machine. Pipeline durability lives in `pipeline_runs` and
  `pipeline_stages`, not in the scheduler. A process killed mid-stage resumes from the last
  completed stage on restart, with a reaper recovering stale runs by heartbeat.
  **Verification:** integration test starts a multi-stage pipeline, kills the process mid-stage,
  restarts, and asserts the run completes without repeating a completed stage or skipping the
  interrupted one. Windows Update will reboot this machine without asking, so this is mandatory.

- [ ] **REQ-015**: Token lifecycle with transactional rotation. TikTok's **access** token expires
  daily (`expires_in` = 86400) `[V]`. The **refresh** token is valid 365 days
  (`refresh_expires_in` = 31536000) and TikTok documents only that the returned value "may be
  different than the one passed in the payload. You must use the newly-returned token if the value
  is different" `[V]`. Whether rotation invalidates the predecessor is **undocumented** — treat as
  unknown and design for the pessimistic case.

  > **Correction (SPIKE-002, 2026-08-24).** The brief §B7 describes this as a "single-use rotating
  > refresh token" expiring daily and tags the row `[V]`. The primary docs do not support
  > "single-use", and the daily expiry applies to the access token only. Under the project's own
  > tagging rules the single-use claim is `[M]` at best. The severity is lower than the brief
  > implies — a rotation bug is recoverable for up to a year, not overnight — but the lockout
  > shape is unchanged, so the design below is unaffected.

  The system uses a write-ahead intent marker: the token about to be spent is durably recorded
  before the POST, and the new tokens are persisted while the marker is cleared in one
  transaction. A crash in the window between TikTok issuing a replacement and the system recording
  it cannot always be survived — but it must always be **detected on restart** and escalated.
  Detection is the requirement; survival is not always possible. A pre-flight auth check runs
  before every scheduled post. **On the bridge path that check is the account-status call where
  Zernio exposes one** — `creator_info` for TikTok — and Zernio documents **no** account-status
  endpoint for Instagram or Facebook; that absence is recorded here and as an `OPT-OUT` row in
  `.planning/phases/02-publish-path/COVERAGE.md` rather than being silently skipped, and it is
  typed in code as `AccountStatusUnavailable` mapping to a logged `publish.preflight_skipped`
  (RESEARCH Open Question 3, resolved 2026-08-27). Any refresh failure pages the operator the same
  day. Meta uses
  long-lived Page tokens or, preferably, a Business Manager System User token, which is not tied to
  a human's login session.

  **Verification:** test exercises refresh rotation twice and asserts the persisted token matches
  the last issued one; a crash injected between "refresh succeeded" and "token persisted" is
  asserted to leave a **detected** state that escalates, not a silent one; the same scenario under
  the optimistic reading is asserted to self-heal through the identical code path. Pre-flight check
  test asserts a scheduled post aborts and pages rather than failing at the platform call.
  **Status: design validated against a mock in SPIKE-002 half A (10/10 scenarios). Live
  confirmation pending credentials.**

- [x] **REQ-016**: Metrics pulled and persisted continuously. Instagram Insights are retained only
  **90 days** `[V]`, so the system maintains its own warehouse in `metrics_timeseries` and never
  relies on retroactive platform queries. Facebook rate limiting is Business-Use-Case based with an
  `X-Business-Use-Case-Usage` header — read it and back off proactively rather than reacting to 429s.

  > **Amendment (D-45, 2026-08-27).** The named backoff mechanism is **not visible on the path this
  > project chose.** D-29/D-31 publish through the Zernio bridge, so Meta's
  > `X-Business-Use-Case-Usage` header is returned to *Zernio*, not to us — we never see the
  > response that carries it. As originally written, "a test asserts the header is parsed and
  > honored" is a verification nothing on the bridge path can satisfy, and passing it would have
  > required either a test asserting against a header we fabricated or a quietly weakened one that
  > still claimed the strong thing.
  >
  > The requirement's **intent is unchanged and is met**: never discover a rate limit by hitting a
  > 429 blind. `metrics/collector.py` parses and honors **Zernio's own** rate-limit signalling —
  > `Retry-After` on a 429 (reactive) and `X-RateLimit-Remaining` running down (proactive, which is
  > the half that actually satisfies the intent). If Zernio ever surfaces the upstream Meta header,
  > that will be honored too; `connectors/zernio_client._rate_limit_from` already reads whatever
  > `X-RateLimit-*` / `Retry-After` fields a response carries, so forwarding is the only missing
  > piece.
  >
  > Recorded rather than silently satisfied, for the same reason as REQ-015's correction above: a
  > verification sentence that describes a mechanism the code cannot see is worse than no sentence,
  > because the next reader takes it as evidence the mechanism was tested.
  >
  > **What this amendment delegates (added 2026-08-28, UAT test 7).** Backing off against Zernio's
  > budget is not the same as backing off against Meta's. On the bridge path, compliance with
  > *Meta's* rate limits is **delegated to Zernio and cannot be verified from our side** — we do not
  > see the header, so we cannot confirm the provider honors it, and Meta-side exhaustion reaches us
  > only as whatever error Zernio chooses to return. This is defensible, because Zernio's budget is
  > the only one our own calls can exhaust, and it is the honest reading of what changed: REQ-016's
  > original clause was about Meta's limits specifically. Stated plainly so no later session reads
  > this amendment as "we handle Meta's rate limits". What we handle is Zernio's. Revisit if the
  > adapter ever moves to `api` (REQ-032), where the header becomes ours again and the original
  > clause applies unamended.

  **Verification:** test asserts a scheduled collector writes `metrics_timeseries` rows for every
  live publication on its cadence, and that a gap in collection is surfaced as an alert rather than
  silently tolerated. Backoff test asserts **Zernio's `X-RateLimit-Remaining` / `Retry-After`** are
  parsed and honored — proactively, before a 429 — per the D-45 amendment above; Meta's
  `X-Business-Use-Case-Usage` is honored if and when the bridge forwards it.

- [ ] **REQ-017**: Selector-first extraction with LLM self-heal. A frontier model generates
  CSS/XPath selectors once per page template; steady-state extraction runs those selectors
  deterministically. The LLM is re-invoked only when a selector returns empty or malformed data,
  plus a weekly canary check per target. This is not a cost decision — at this volume full LLM
  extraction would run under $5/month. It is about failure quality: a broken selector fails loudly
  and monitorably; an LLM handed an unexpected page returns plausible-looking garbage silently
  (Brief §A2). Selector churn is the normal operating condition: TikTok's frontend changes every
  2–4 weeks, Instagram rotates GraphQL `doc_id` values every 2–4 weeks as a deliberate anti-scrape
  measure `[V]`.
  **Verification:** test deliberately breaks a selector and asserts the self-heal path fires,
  produces a working replacement, and records the event; asserts a malformed-but-non-empty response
  also triggers heal rather than being ingested.
  **Status after 04-04: the VERIFICATION CONTRACT above is MET in both clauses, and the box stays
  unchecked. Read the second paragraph before checking it.**
  Clause 1: `tests/test_selector_heal.py::test_a_broken_selector_heals_to_a_working_replacement_and_is_recorded`
  breaks the selector by rotating the container id on a fixture page, drives the real heal loop,
  and asserts the replacement WORKS by re-running it (2 validated rows), that it is persisted with
  `heal_count`/`last_healed_at`, and that `research.heal_attempted` + `research.heal_succeeded`
  carry both the old and new selector. Clause 2: "malformed" is defined by the page template's
  Pydantic schema and by nothing else — `CompetitorPostExtract` is `strict=True`, so a `playCount`
  arriving as the display string `"1.2M"` is a **detectable event** rather than a coerced integer.
  Three malformed reasons all route to heal and none is ever ingested: `schema_violation`,
  `unshapeable`, and `in_band_refusal` for the HTTP-200-carrying-`{"code":40101}` shape 04-01
  measured on TikTok. Three controls stand between a model's answer and the store, each
  mutation-verified: ledger-before-call, a grammar cage checked before execution, and re-run +
  same-schema validation before persist. Disabling any one turns tests red (04-04-SUMMARY records
  which and how many).
  **What is NOT proven, and is the reason the box is unchecked.** (a) **No selector here has ever
  seen a live page.** The fixtures in `tests/fixtures/research/pages/` are `[M]` — CONSTRUCTED to
  the page shapes SPIKE-003's vendor-blog sources describe, never captured, because live scraping
  is gated on the residential proxy REQ-013 clause 1 also waits on. The machinery is proven; the
  seeded selectors matching the real 2026 TikTok/Instagram DOM is unknown. (b) This requirement's
  own first sentence says **"a frontier model generates CSS/XPath selectors once per page
  template"** — no model has generated one. The two seeded selectors are hand-written, and every
  heal in the suite is driven by an injected fake or a faked SDK stream at zero cost. The
  production model path IS proven wired (`test_the_production_model_call_really_drives_run_structured_call`
  fakes only `claude_agent_sdk.query`, exercising the real `run_structured_call`, the real options
  construction and the real budget), but it has never produced a real answer. (c) The requirement
  also names a **weekly canary check per target**; that is not built. Checking this box would
  promote "the repair mechanism works on fixtures we wrote" to "selector-first extraction works",
  which is the `[M]`-laundered-into-fact move this project is most likely to die of.

- [ ] **REQ-018**: Five pre-publish QA gates. Vision-model QA against a rubric (garbled text,
  artifacts, warped logos, brand-color match); CLIP-based aesthetic score with a 1–10 gate;
  safety/NSFW moderation as a hard gate; perceptual-hash duplicate detection against a rolling
  window of recent posts per asset; `ffprobe` spec validation against a hard-coded table (9:16,
  1080×1920, H.264+AAC, duration and file size within platform limits).
  **Verification:** test drives a deliberately failing artifact through each gate individually and
  asserts each blocks publication; asserts a near-duplicate of a recent post is caught by phash.
  **Status after 03-01:** engine built and running live on the image path -- five verdicts into
  `content_variants.qa_json`, cheapest-first, short-circuiting, and `all_passed` treats a skipped
  gate as a failure so a variant failing ANY gate is never selected. NOT yet complete against the
  contract above: deliberately-failing artifacts exist for the SPEC gate (wrong dimensions) and the
  SAFETY gate (`contains_minor`), but not yet for `garbled_text`, the aesthetic floor, or a real
  phash near-duplicate, and the spec gate's VIDEO branch raises `ToolUnavailable` until 03-05
  installs ffprobe. Left unchecked deliberately: "the gates run" is not "each gate was proven to
  block".
  **Status after 03-03:** the IMAGE half of the verification contract is closed. Every one of the
  five gates now blocks a deliberately-failing artifact, driven individually: spec (800x600, 03-01),
  phash (one composition re-encoded at q95 vs q40 -- a real near-duplicate, not an identical file),
  vision_qa (a Pillow-composited garbled headline, judged LIVE, with a correctly-spelled twin as the
  control), aesthetic (a flat text card scoring below the floor, judged LIVE), and safety (a
  generated minor and a luck-iconography image, both judged LIVE and both blocked, the latter while
  its caption passes every blocked term). `generation/compliance.py` adds the caption half: yaml-
  driven word-boundary term matching with DENY/REVIEW tiers and D-49's Facebook disclosure.
  STILL NOT COMPLETE, and deliberately still unchecked: this requirement's own text names `ffprobe`
  spec validation against a video table (9:16, 1080x1920, H.264+AAC, duration and file size). The
  spec gate's VIDEO branch still raises `ToolUnavailable`; **plan 03-05** installs ffprobe. There is
  no deliberately-failing artifact for a gate that cannot run, and the ROADMAP criterion 03-03 was
  written against covers only the image half. Closing the requirement on the strength of the
  criterion would be promoting partial evidence to a completed claim.
  **Status after 03-05:** the `ffprobe` clause is MET. ffmpeg/ffprobe 9.0.1-essentials are
  installed at `C:\ProgramData\media-system\ffmpeg\bin\` by `ops/install_ffmpeg.py`, the spec
  gate's video branch validates codec / resolution / audio-stream presence / duration / file size
  against the hard-coded table, and FIVE deliberately-failing artifacts are driven through it as
  real encodes rather than mocked probe responses: 1280x720, VP9, no-audio-stream, 1.5s, and a
  four-violation pile-up, plus a corrupt file. `ToolUnavailable` is preserved for a genuinely
  absent ffprobe so "we could not check" never collapses into "we checked and it is broken".
  **STILL PARTIAL, and the reason is now a different one -- read it before checking this box.**
  On the VIDEO lane only the SPEC gate has a deliberately-failing artifact. The other four gates
  DO run on video, and a failing verdict does leave `is_selected` false (asserted), but they judge
  a SINGLE STILL extracted at `VIDEO_STILL_TS`, and none has been driven with a video-specific
  failing artifact. The concrete gap that matters for this asset: a cut whose frame at 0:01 is
  clean and whose gambling iconography appears at 0:12 passes the safety gate, whose 18+ floor is
  a hard rule with no override path. That is a real publish-harm scenario, not a theoretical one.
  Closing it needs multi-frame sampling, which multiplies the model calls by the sample count and
  is therefore an operator cost decision rather than an executor's. Recorded as a Known Stub in
  `03-05-SUMMARY.md`. Four executors have now declined to check this box; each time for a
  different, narrower reason, which is the ledger working.

- [x] **REQ-029**: Facebook is a redistribution channel only. Cross-post the same Reels natively
  (uploaded, not shared as a link). No bespoke Facebook content calendar, no link posts. Facebook
  organic engagement averages **0.15%** across 25M posts / 130,683 Pages, roughly 17× below TikTok,
  and link posts score **0.05%** `[E]`.
  **Verification:** test asserts the Facebook publisher rejects a link-post payload and that no
  calendar generator emits Facebook-exclusive content items.

- [x] **REQ-030**: Structured output everywhere. Agents return schema-validated Pydantic objects,
  never prose the orchestrator has to parse. JSON Schema draft-07. `error_max_structured_output_retries`
  is handled as a stage failure routed to the dead-letter path, not as a crash.
  **Verification:** test asserts every agent invocation site passes a schema; asserts a forced
  structured-output failure lands in `dead_letter` with the stage marked failed and the pipeline
  still resumable.

- [x] **REQ-031**: One SDK session per pipeline stage. Application state lives in the database,
  never in an ever-growing conversation. `resume` is used only for genuine within-stage follow-ups;
  a week-old session is never resumed.
  **Verification:** test asserts each stage entry creates a fresh session and that no session id is
  persisted across a pipeline-run boundary.

- [x] **REQ-032**: TikTok audit readiness track. Public website live on the exact registered domain
  with visibly linked Privacy Policy and Terms of Service; demo video covering the complete
  end-to-end flow for every requested scope; written justification per scope; the application framed
  as a media agency system operating brand accounts, because TikTok's stated disqualifier is apps
  for private or personal use `[V]`. Until audit passes, TikTok publishing is `SELF_ONLY` and capped
  at 5 posting users per 24h. This is the only item in the project with a multi-week (3–6 week)
  external dependency and it gates all public TikTok posting.

  > **Escalated (SPIKE-002, 2026-08-24).** The public HTTPS endpoint is not merely an audit
  > artifact — it is a **prerequisite for completing OAuth at all**. TikTok requires registered
  > redirect URIs to be absolute, `https`, static (no query parameters), fragment-free, ≤512 chars,
  > ≤10 per app `[V]`. An `http://localhost` callback is rejected, so there is no purely-local
  > OAuth path. This moves the site from parallel-track to a Phase 2 blocking dependency.

- [x] **REQ-033**: Synthetic signal is structurally distinguishable from measured evidence, and can
  never become evidence. **Written 2026-09-08** — Phase 8's ROADMAP entry promised "a new provenance
  requirement" and none was ever written, so the phase had no requirement ID to trace to. This is it.

  Every record carrying a judgement about content records **where that judgement came from**, as a
  **column with a `CHECK` constraint — never a comment, a naming convention, or a boolean flag set
  by the writer's good intentions.** The distinction that must survive every hop: a *synthetic
  prior* is something the system imagined; an *observed posterior* is something the world did.

  Four things follow, and each is testable:

  1. **A sandbox verdict may never reach `post_scores`, `posteriors`, `playbook`, or a strategy
     activation.** Enforced by an AST scan with a derived scope plus a planted violation, in the
     shape `tests/test_scorecard_writer.py` already proves for REQ-007's writer chokepoint — Rule W
     over string-literal writes and Rule D refusing composed SQL near a guarded table, since Rule W
     is structurally blind to it.

  2. **REQ-005's evidence threshold counts own-observations ONLY.** A synthetic verdict must not
     advance any counter that gates a strategy change. Passing the threshold on imagined data is the
     precise failure this forecloses.

  3. **REQ-006's posteriors never blend synthetic and measured** into one number. A credible interval
     over a mixture of the two describes nothing real, and would read as ordinary evidence.

  4. **Provenance is recorded at WRITE time by the schema**, not asserted at read time by a caller.
     A reader must not need to know which writer produced a row in order to trust it.

  **Why this is a requirement and not a Phase 8 design note:** the sandbox is the first component
  that manufactures a judgement about content without observing anything. Once such a thing exists,
  every downstream consumer of `playbook` and `posteriors` inherits the burden of not confusing it
  with measurement — and CLAUDE.md's central failure mode is exactly this, an `[M]` laundered into a
  fact somewhere in the chain, after which the system optimises confidently toward something that
  was never true. Provenance-as-a-column is the structural defence.

  Constrains **REQ-005**, **REQ-006**, **REQ-007**. Introduced by Phase 8; binding on every later
  phase that reads a playbook entry or a posterior.

  **EXTENDED TO THREE PROVENANCE CLASSES — amended 2026-09-08 (D-65, Phase 9).** The text above was
  written distinguishing two classes — *synthetic* versus *measured* — because the sandbox was, at
  the time, the only component manufacturing a judgement nobody observed. Phase 9's frequency
  override (D-64) introduces a third: an **operator** decides a channel's posting cadence directly,
  which is neither the system imagining something (*synthetic*) nor the world producing a result
  (*measured*). That decision needs its own name rather than being folded into either existing one,
  because folding it in would be the exact laundering this requirement exists to forbid — an
  operator's own call, on a row a later reader has no way to tell apart from data the world
  produced.

  The three classes, each with a real table instance:

  - **measured** — the world did it. Ordinary observed evidence: `post_scores`, `posteriors` fed
    from real published performance.

  - **synthetic** — the system imagined it. `sandbox_verdicts.provenance CHECK (provenance IN
    ('sandbox'))`, migration 018.

  - **human-directed** — an operator decided it directly. `frequency_overrides.provenance CHECK
    (provenance IN ('human-directed'))`, migration 019.

  This was Phase 9's addition, not a re-litigation of Phase 8's design: D-65 explicitly chose to
  extend REQ-033's existing vocabulary rather than mint a REQ-034, so that "how do we know where a
  judgement came from" stays one requirement a reader has to know, not two. Each table's provenance
  column keeps its **own narrowly-scoped `CHECK`** — a closed, per-table vocabulary, never one shared
  enum column spanning tables with different meanings for the same value. `sandbox_verdicts`'s and
  `frequency_overrides`'s `CHECK` constraints above are two instances of the same now-three-class
  principle, not two different mechanisms, and neither is a template for a fourth table to reuse
  verbatim — a fourth table's own provenance vocabulary, if one is ever needed, gets its own `CHECK`
  naming its own closed set.

  Additionally pinned by SPIKE-002: `creator_info` (`POST /v2/post/publish/creator_info/query/`)
  must be queried before **every** direct post — TikTok mandates it for UX-guideline compliance.
  It is a required step in the publish path, not an optimization.
  **Verification:** checklist artifact under `.planning/` tracking site live, policy pages linked
  and reachable on the registered domain, demo video recorded per scope, submission date, and
  current audit status. Code-side: a config flag gates public-visibility posting and a test asserts
  the TikTok publisher refuses non-`SELF_ONLY` visibility while the flag is unset.

### Generation

- [x] **REQ-025 - AMENDED 2026-09-10 (D-68). The LOGO is composited, always. The caption-side copy
  block may be rendered by the image model through ONE typed path, and is then verified against the
  exact strings at full resolution.**

  The original rule: text, logo and CTA composited programmatically, never baked in by the image
  model, because "even the best text-rendering model is probabilistic; misspellings and kerning
  artifacts recur at scale, and an unattended pipeline cannot tolerate a non-zero per-post chance of
  garbled text reaching a feed (Brief SS-A4). Compositing gives 100% brand-font fidelity, is nearly
  free, and versions cleanly."

  **What changed it: a measured A/B on this asset own brand, not an opinion.** Same scene, same
  headline and CTA, both 1856x2304, one composited and one model-rendered by `nano_banana_pro`,
  judged by the operator at full resolution. The model-rendered frame spelled both lines correctly
  with clean kerning and typographic apostrophes, and lit the scene FOR the type. The composited one
  painted white type onto a near-white plate and overflowed its band - a contrast defect, not a
  typographic one, but the published result is what counts. Operator ruling: use the model "whenever
  doing images with text overlay".

  **What keeps the amendment narrow, because "the model got better" is not a control:**
  - The free-form path is UNCHANGED. `_refuse_text_render` still refuses a scene prompt containing a
    text-render marker and `_refuse_text_render_params` still refuses the vendor passthrough, so no
    agent can talk its way into rendered text.
  - The ONLY way text reaches the model is `briefs.RenderText`, a typed argument whose instruction is
    BUILT from named fields rather than accepted as prose. A caller cannot phrase the request, so it
    cannot phrase it into a logo, a watermark, or a line nobody reviewed.
  - Because the exact strings are known, they are checked against the rendered pixels. The old rule
    prevented garbled text by never asking; this one asks and then verifies, and that trade is sound
    only while the verification is real.
  - **The logo is excluded and stays composited.** It is an exact artifact with a misuse-and-
    restrictions document behind it, and a model asked for a wordmark draws something
    wordmark-SHAPED, which is worse than drawing nothing.

  **Verification:** the AST tripwire is unchanged and still proves `build_generation_brief` is the
  only constructor of a generation prompt. Added: `qa_gates` `text_fidelity` runs at FULL native
  resolution (not the 1024px inspection copy, whose own docstring concedes "a defect visible only at
  full resolution could pass" - precisely this defect), transcribes what is rendered without
  correcting it, and fails the variant on any expected string that is missing after folding case,
  curly quotes and whitespace but never letters. `all_passed` treats it as fatal when present and
  absent when no text was requested.

- [x] **REQ-026**: Audio rights we control. Platform-native music libraries are structurally
  unusable here: TikTok's Commercial Music Library is cleared for TikTok only and clearance is lost
  the moment audio is cross-posted or downloaded for external editing; full consumer libraries are
  personal-use only for Business accounts, with real copyright-strike exposure `[V]`. Since this
  architecture cross-posts one creative to three channels, use generated or licensed audio only.
  **Verification:** test asserts no publish payload references a platform-native audio id, and that
  every video artifact's audio track traces to a controlled-rights source recorded in
  `generation_jobs`.
  **Status after 03-05: COMPLETE.** Both clauses hold, and the enforcement is structural rather
  than conventional. `generation/assembly.py` accepts `audio_source` as the `SILENT` sentinel or
  `generation_job:<id>` and REFUSES anything else at plan CONSTRUCTION -- before any clip is
  generated, so the control fires before the money rather than after it. `generation/voices.py`
  is the only producer of the second shape and returns `audio_source`/`audio_path` as a pair, so
  the rights trace is not something a caller has to remember to compose. The `generation_jobs` row
  carries the script, `voice_id`, `voice_type` and an explicit `audio_rights: generated` key.
  The payload clause is an AST scan (`tests/test_audio_rights.py`) over `generation/`,
  `connectors/` and `publish/`, delimited to exclude prose -- `assembly`'s own refusal message
  names TikTok's Commercial Music Library in order to forbid it, and a scan flagging that would
  have exactly one available fix: stop explaining the rule. Mutation-verified by adding a real
  `music_id` key to `connectors/payload_builders.py` (scan went red) and by turning the audio
  refusal into a no-op (2 red). The scan's own coverage is checked: any package containing a
  payload builder must be in `SCANNED_PACKAGES`.
  Live proof: one real TTS line through `text2speech_v2` (0.15 credits quoted by dry run, balance
  912.99 -> 912.84 -- exactly as quoted). Silence is a first-class option and the default, not a
  degraded mode: most feed video is watched muted, and treating silence as a last resort is what
  pushes people toward a music library.

### Learning Loop

- [~] **REQ-019**: Composite objective with hard guardrails, never raw engagement. A brand-safety
  floor as a hard gate — failing content is excluded from the reward pool entirely, not
  down-weighted. Negative signals (unfollows, "see less often", negative-sentiment ratio, reports)
  carry **veto power** over reinforcing an otherwise high-engagement post. The same winsorization
  applied to the reward signal, so one clickbait-adjacent spike cannot drag strategy toward it.
  Unconstrained engagement optimization can perform worse than a random-recommendation baseline on
  user utility, and can underperform quality-based optimization on realized engagement itself
  (Immorlica, Jagadeesan & Jin, WWW 2024, validated on real Twitter data) `[E]`.
  **`[~]` not `[x]` since 2026-09-08 (06-VERIFICATION NF-3):** the veto mechanism is real and total;
  `negative_signal_flag` has NO SOURCE, so every scored row ships the typed absence
  `negative_signal_unmeasurable=true` with no proxy. The guardrail cannot fire on a signal nothing
  measures. See the status table.
  **Verification:** test asserts a safety-gate failure removes a post from the reward pool entirely;
  asserts a high-engagement post with a negative-signal flag does not reinforce its attributes;
  asserts reward winsorization is applied before posterior update.

- [~] **REQ-020**: Percentile-relative, log-transformed, winsorized scoring, plus a breakout rate.
  A post's score is its percentile within its own channel's comparable posts over a trailing 90
  days, not a raw count. Counts are log-transformed before averaging; the top 1–5% is winsorized
  before computing trend metrics. Two metrics are tracked because they sometimes conflict: a robust
  central metric **and** a breakout rate (% of posts exceeding the 90th percentile of trailing
  history) — optimizing the median alone systematically suppresses the risk-taking that produces
  breakouts. Engagement rate is reach-based, not follower-based, wherever the API exposes reach.
  Benchmarks are tier-relative (nano/micro/mid/macro/mega), and accounts are re-tiered as they grow
  `[E]`.
  **`[~]` not `[x]` since 2026-09-07 (06-REVIEW WR-02):** the tier-reclassification clause has no
  production path — `retier_channel` has no caller and no follower count exists anywhere in this
  system to give one. See the status table.
  **Verification:** test asserts `post_scores.percentile_rank` is computed against same-channel,
  same-format trailing-90d history; asserts breakout rate is tracked separately from the central
  metric; asserts a channel's tier reclassification changes its benchmark.

- [ ] **REQ-021**: Attributes tagged before publish, calendar deliberately decorrelated. Every post
  gets a fixed-schema `content_attributes` row (hook type, format, topic cluster, CTA type, length
  bucket, time block, trend-audio use, template id) **before** publishing, not inferred after. The
  calendar is partially constructed as a fractional factorial design so attribute combinations are
  decorrelated — question-hooks must not always land on Tuesdays. This costs creative freedom and is
  the only way to get valid attribute-level reads; naive regression on organically-produced posts is
  badly confounded (Brief §A5).
  **Verification:** test asserts publishing is refused for a content item with no
  `content_attributes` row; a correlation test over a generated quarter asserts pairwise attribute
  correlation stays below a defined ceiling.

- [~] **REQ-022**: Bayesian hierarchical pooling across channels and assets. Each channel's response
  to an attribute is modelled as drawn from shared platform-level and global distributions, so a
  channel with 12 posts borrows strength from every other channel's evidence on the same attribute
  while genuinely channel-specific effects still surface. The key property is shrinkage: thin data
  is pulled toward the pooled estimate, consistent data is trusted on its own. This is why running
  multiple assets is a statistical asset and not merely a business one (Brief §A5).
  **`[~]` not `[x]` since 2026-09-08 (06-VERIFICATION NF-3):** `pooling_shrinkage_k` is null and the
  production path raises `ShrinkageStrengthNotSet`; `posteriors` has no channel column, so a
  channel-scoped belief has nowhere to record which channel it is about. See the status table.
  **Verification:** test asserts a 12-observation channel's posterior sits between its own raw rate
  and the pooled rate; asserts a channel with strong consistent contrary evidence is *not* shrunk to
  the pool.

- [~] **REQ-023**: Symmetric promotion and demotion, rollback as a data operation. A challenger
  strategy is demoted on the same evidence threshold that promoted it — asymmetry biases the system
  toward accumulating bad changes. Proposals are validated on **held-out** data, never on the same
  posts that motivated them. Multiple candidates stay alive rather than one evolving state (the
  GEPA Pareto-frontier property that prevents collapse into a single brittle overfit prompt). Every
  change is reversible: `strategies` is fully versioned with a parent chain and evidence references,
  so rollback is a data operation, not a re-derivation. Rollback frequency is logged as a health
  metric of the proposal process — near-zero means the bar is too high to ever learn.
  **`[~]` not `[x]` since 2026-09-08 (06-VERIFICATION NF-3):** both governance keys are null, so
  promotion and demotion both raise on the production path, and no strategy has ever been promoted —
  production holds zero `post_scores` rows. See the status table.
  **Verification:** test asserts promotion and demotion read the same threshold constant; asserts
  validation set is disjoint from the motivating set; asserts a rollback restores the prior active
  strategy version without regenerating it; asserts rollback frequency is recorded.

- [~] **REQ-024**: Platform step-change detection freezes strategy updates. Each channel's own
  30-day rolling median is tracked as a time series and step-changes are flagged. On detection,
  strategy updates for that channel freeze for a cycle rather than attributing a platform shift to a
  content decision. A simultaneous drop across unrelated assets on the same platform is treated as
  overwhelmingly platform-side.
  **`[~]` not `[x]` since 2026-09-08 (06-VERIFICATION NF-3):** `step_change_sensitivity` and
  `step_change_freeze_cycles` are both null and both raise on the production path; the cross-asset
  clause needs two real independent assets and production has one. See the status table.
  **Verification:** test injects a synthetic step-change and asserts strategy updates for that
  channel are blocked for the defined window; asserts a correlated cross-asset drop is classified
  platform-side rather than content-side.

- [x] **REQ-027**: Strategies are versioned with a parent chain and evidence references.
  `strategies` carries `version`, `parent_version_id`, `constraints_json`, `hypotheses_json`,
  `status` (draft / challenger / active / superseded / rolled_back), `created_by_agent` and
  `evidence_refs`. The CMO's output is **binding constraints, not narrative** — hierarchical-planning
  research shows a paragraph specialists "keep in mind" produces drift, while a small set of hard
  constraints and KPIs does not.
  **Verification:** schema test asserts the parent chain is walkable to root and that
  `evidence_refs` is non-empty for any strategy in `active` status.

### Autonomy and Interface

- [ ] **REQ-028**: Autonomy graduation criteria live in code, not prompts. The approval gate is
  **per-channel** and graduating: every post is queued at launch; a **channel** auto-graduates to
  unattended once its rolling quality-gate pass rate and human-approval rate both hold above
  threshold for a defined number of cycles; any safety-gate failure or manual rejection demotes it
  back. **Verification:** test drives a **channel** through the graduation threshold and asserts
  autonomy level advances; injects a safety-gate failure and asserts immediate demotion; asserts the
  criteria are read from code/config and are not reachable by any agent.

  **AMENDED 2026-09-08 (D-58, operator), per-asset → per-channel.** The original wording said
  per-asset; `db/migrations/002_full_schema.sql:97` has held `channels.autonomy_level` — a
  per-CHANNEL column — since the schema was ported, with a comment naming Phase 7 as owner of its
  vocabulary and transitions. The schema's grain is the correct one and the requirement is what
  changed. Why: the operator's own roster holds 35,000 Facebook followers against 1,885 on
  Instagram for the same brand, and those two channels will earn trust at very different rates. An
  asset-level level is dragged by the weakest channel, or — the dangerous direction — promotes a
  weak channel on a strong one's record. Amended explicitly rather than left to the code, because a
  requirement and an implementation that quietly disagree is how the Phase-5 grain bug happened.

  **Left UNCHECKED after 07-02, deliberately, on REQ-009's precedent.** All three of the
  verification clauses above are satisfied by tests, and the state machine is complete in both
  directions — but the requirement's own body says a channel "auto-graduates", and nothing calls
  `ops.graduation.review_channel` on a schedule, while an `unattended` channel does not currently
  publish at all. Ticking the box would hide two named gaps behind a satisfied verification
  contract. See the traceability row for the full status and `.planning/WINDOWS.md` #45 / #46.

---

## v2 Requirements

Acknowledged, deferred, not in the current roadmap.

- **Recraft Brand Style** for hex-exact brand-color enforcement across generations — add only if
  brand-color drift becomes a problem worth solving (Brief §A4).

- **`pgvector` semantic retrieval** — Postgres full-text plus structured tags covers a corpus of
  thousands of rows. Add only if semantic retrieval proves necessary. (Was `sqlite-vec` before the
  2026-08-24 move to Supabase Postgres.)

- **OpenTelemetry** — at this scale, logging `ResultMessage` fields into `agent_runs` beats standing
  up an OTEL stack. Wire it later only if debugging gets genuinely hard.

- **Cloudflare Tunnel** — add later only to show someone the dashboard without installing Tailscale.
- **Remotion** for animated caption styling — only if the styling justifies the setup over ffmpeg
  burn-in.

- **A standing trends agent or a standing SEO agent** — deliberately folded into stages and skills
  for now. The roster is a Python dict; adding one is a config change, not a rewrite.

- **A fourth asset** — the cost model fits inside the budget with room for one.

---

## Out of Scope

| Feature | Reason |
|---------|--------|
| Automated liking, following, comment-spraying | Explicit, enforced platform violation with a documented ladder on TikTok `[V]`. Permanent exclusion — see REQ-003. |
| Per-post A/B significance testing | Power-law variance (α ≈ 1.8–2.35) needs ~60–150+ observations per arm; at 3–5 posts/week that is 4–8 months per variant `[E]`. Either never triggers or gets its threshold lowered until it fires on noise. |
| Per-agent credit assignment as the weekly signal | Attribution is protocol-dependent; introspective removal showed negative R² against ground-truth ablation in hierarchical CMO-led topologies `[E]`. Actively misleading, not merely noisy. Coarse quarterly LOO calibration only. |
| Bespoke Facebook content calendar / Facebook link posts | Facebook organic engagement 0.15%, links 0.05%, ~17× below TikTok `[E]`. |
| Banned-hashtag blocklist logic | `[F]` — checked directly. No platform has ever published such a list; claims trace to unverifiable crowdsourced lists. The real documented risk is generic hashtag stuffing correlating with lower Instagram reach. |
| Account "warming" routines | `[F]` — every source describing it sells warming services. The evidenced-adjacent safe version is only: no bulk uploads, no identical captions across accounts we control, no immediate external links. |
| Hard-coded hook-timing percentages | `[F]` on the numbers — "70% decide in 3 seconds", "84.3% of viral videos use a hook trigger" trace to a single source with no disclosed methodology. |
| Hard-coded optimal caption length | No large-sample study found. Genuine evidence gap; say so rather than inventing a target. |
| An imported time-to-traction benchmark | "0 to 10K in 30 days" case studies are `[F]` — self-reported, unverifiable, survivorship-biased. Measure it from our own account cohort. |
| Meta App Review | Development Mode with owned accounts as Testers covers everything we need `[V]`. |
| TikTok Research API | Creators, advertisers and commercial users explicitly not eligible `[V]`. |
| Reddit as an automated source | Responsible Builder Policy 403s unauthenticated endpoints; commercial pricing ~$12,000/month `[V]`. |
| Meta Content Library | Academic and nonprofit only, via ICPSR `[V]`. |
| Midjourney | No official API; ToS prohibits automation `[V]`. |
| Platform-native music (TikTok CML, Meta Sound Collection) | Clearance is per-platform and this architecture cross-posts one creative to three channels `[V]`. |
| Celery, Temporal, Prefect, Dagster, Redis, any vector DB, React or any frontend framework, Docker, WSL2, LangGraph, message brokers | Each considered and rejected in Brief §B4. Adding one requires an explicit argument first. **Postgres was on this list and was removed by operator override on 2026-08-24** — see PROJECT.md Key Decisions. |
| Stories as a growth channel | `[M]` and pointing the other way — Stories are relationship- and recency-driven, a retention surface for existing audience, not a discovery surface. |

---

## Traceability

Each requirement maps to a primary phase. Where a requirement is genuinely enforced across a
boundary, the reinforcing phase is named — the primary phase is where its verification contract
lands.

| Requirement | Phase | Also enforced in | Status |
|-------------|-------|------------------|--------|
| REQ-008 Invariants read-only | Phase 01 | — | Complete (01-05) |
| REQ-009 Spend capped in code | Phase 01 | Phase 03, Phase 04, Phase 05 | **Partial** — see note; Phase 03's generation call sites now carry their own ledger-ordering proof (03-01), which is what the note asks each spending phase for; 03-02 adds the failure-path half — the ledger row survives every failure class, and an ambiguous submit is recorded as `submitted` rather than `failed` so credits spent on a job we never got a handle for stay reconcilable; **Phase 04's only spending call site (`research/tagging.py`) carries the same proof (04-02)** — check-cap → ledger → call per batch, asserted by observing the ledger AT call time, and mutation-verified: moving the INSERT one statement later turns exactly one test red out of twenty-two while every presence-only assertion stays green; **Phase 05's five strategy call sites carry the same proof (05-01)** — one shared reservation-then-reconcile helper in `strategy/__init__.py` rather than five re-derivations, ordering asserted by a transport that reads `cost_ledger` at the instant it is called, and mutation-verified with the same result: moving the INSERT after the call leaves the presence-only test green. `run_agent_stage` gained `on_cost` so the CMO's session reconciles against a measurement like every bounded call already did. The absence path was exercised LIVE and unplanned — a budget refusal surfaced with no `ResultMessage`, so `on_cost` never fired, the reservation stood at its ceiling and `strategy.model_cost_unmeasured` was written, recording the absence as an absence rather than replacing it with a plausible number |
| REQ-010 Permission discipline | Phase 01 | — | Complete (01-05) |
| REQ-014 Crash-resume state machine | Phase 01 | — | Complete (01-01) |
| REQ-027 Versioned strategies | Phase 01 (schema) | Phase 05, Phase 06 | Complete (01-03) |
| REQ-030 Structured output everywhere | Phase 01 | all phases | Complete (01-05) |
| REQ-031 One session per stage | Phase 01 | — | Complete (01-05) |
| REQ-001 Idempotent publishing | Phase 02 | — | Pending |
| REQ-002 AI disclosure always set | Phase 02 (flag) | Phase 03 (C2PA embed) | **Partial** — flag done (02-04); C2PA embed done (03-01), embedded-and-internally-verifiable `[V]`. Whether a platform surfaces a label from our self-signed issuer is `[M]`, untested, and NOT claimed — D-49's caption route remains the control |
| REQ-003 No automated outbound engagement | Phase 02 | Phase 05 (Community Manager) | Complete (02-04) |
| REQ-015 Token lifecycle rotation | Phase 02.1 (moved from 02 by D-48) | Phase 02 built the portable half | Pending — portable half done and mock-proven (02-02); LIVE two-rotation proof is Phase 02.1, operator-gated on a TikTok developer app |
| REQ-016 Metrics persisted continuously | Phase 02 | — | Complete (02-05, amended per D-45) |
| REQ-029 Facebook redistribution only | Phase 02 | Phase 05 (calendar) | Pending |
| REQ-032 TikTok audit readiness | Phase 02 (structural) + Phase 02.1 (live audit half, D-48) | starts in parallel at Phase 01 | Pending — 02-03/02-07/02-08 carry the structural parts; the live-audit half moved to Phase 02.1 with the developer app it depends on |
| REQ-018 Five pre-publish QA gates | Phase 03 | — | **Partial** (03-01, 03-03, 03-05) — the IMAGE half is complete and the **ffprobe clause is now MET**: ffmpeg/ffprobe 9.0.1 installed to the machine-scoped path, the video spec branch validates the hard-coded table, and five deliberately-failing artifacts (1280x720, VP9, no-audio, 1.5s, four-violation) are driven through it as real encodes. Still Partial for a narrower reason: on the VIDEO lane only the SPEC gate has a failing artifact — the other four judge a single extracted still, so a defect appearing at 0:12 passes, which matters most for the safety gate's hard 18+ floor. Multi-frame sampling is an operator cost decision |
| REQ-025 Programmatic text compositing | Phase 03 | — | Complete (03-01) — `build_generation_brief` refuses text-render instructions and an AST tripwire proves it is the only prompt constructor; both mutation-verified |
| REQ-026 Controlled audio rights | Phase 03 | — | **Complete** (03-05) — generated-or-silent enforced structurally at `AssemblyPlan` construction (before any spend), `generation/voices.py` the sole producer of a `generation_job:<id>` audio source, and an AST scan over `generation/`/`connectors/`/`publish/` for platform-native audio ids, delimited to exclude the prose that forbids them. Both mutation-verified; one live TTS line proved the trace end to end |
| REQ-013 Identity isolation | Phase 04 | — | **Partial — 2 of 3 verification clauses PROVEN (04-03), and the third is refused rather than approximated.** Clause 3 (no publishing token in the scraper's environment) is proven AT THE SEAM: the pytest process is polluted with every credential family and the child subprocess is asked what it can see — mutation-verified by setting `env=None`, which made the child inherit real live credentials and fail. Clause 2 (no business credential in the browser profile) is proven by a content scan plus a name scan for DPAPI-encrypted stores a content scan is structurally blind to; an unreadable profile refuses rather than passing. **Clause 1 (live egress divergence) is NOT verified and cannot be**: it needs a residential proxy nobody has purchased. It ships as a fail-closed harness — every unmeasured leg raises `EgressIsolationUnverifiable` with the unmeasured IP left `None`, not zero; `worker_scraper/proxy.py` refuses to open ANY browser session with no proxy configured; and the live test SKIPS with `research.identity.NO_PROXY_SKIP_REASON`, which names the secrets entry that activates it. Do not check this box until that skip becomes a pass. **04-05 extends the same fail-closed discipline to a SECOND, orchestrator-side egress path** — `research/trends.py` refuses to query Google Trends with no proxy configured, gate-before-client, mutation-verified — but that is another thing REFUSING, not another thing proven, and it does not move this requirement. It does widen what the purchase unblocks: `research_proxy_url` now gates Trends as well as the scraper. **04-06 adds a third refusing consumer** — the research pipeline's `research_scrape` sub-stage completes as a loud `research.scrape_skipped` no-op keyed off the same entry — and, more usefully, a MACHINE-CHECKED inventory: `tests/test_research_stage.py::test_every_operator_gated_check_still_skips_with_its_named_reason` asserts by AST that each gated test still contains a `pytest.skip()` on its named constant, that each reason still names the entry, the command and the word UNVERIFIED, and **FAILS the moment the secret is stored** with instructions to run the gated check and revisit this row. Clause 1 remains unverified; what changed is that it can no longer stop being a skip without something going red |
| REQ-017 Selector-first + LLM self-heal | Phase 04 | — | **Partial — the verification contract is MET, the requirement is not (04-04).** Both clauses hold end to end: a rotated container id drives the real heal loop to a replacement proven WORKING by re-running it, persisted with heal metadata and logged with old+new selector; and "malformed" is defined by a `strict=True` Pydantic model rather than a heuristic, so a display string `"1.2M"` and an HTTP-200-carrying-`{"code":40101}` refusal both heal instead of being ingested. Three controls, all mutation-verified: ledger-before-call (moving the INSERT after the call turns exactly the ordering test red), the grammar cage (disabling the allowlist leaves 6 injection candidates executing, including one that reaches `extract()`), and validate-before-persist (skipping the re-run turns 4 tests red). **Not checked because three named things are unproven:** no selector has ever seen a live page (fixtures are `[M]` constructed, gated on the same unpurchased proxy as REQ-013 clause 1); no frontier model has ever generated a selector, which is this requirement's own opening sentence; and the weekly per-target canary it also names is not built. **Updated 04-06: the canary IS now built** (`orchestrator/stages/research_stage.py::run_selector_canary` — every `selector_store` row exercised once per scrape stage, before the production sweep, sharing its `HealAttempts` bound, routing a failure into the same `heal_selector` call, persisting nothing; mutation-verified, and a mutation exposed a weak ordering assertion that is now rewritten). **The requirement is still NOT met and the box stays unchecked:** the other two gaps are untouched — no selector has seen a live page, and no frontier model has generated one. The canary cannot even execute today, because `run_scrape` returns before it when no proxy is configured; a real weekly run over a real DOM is what would prove this requirement, and building the mechanism that makes such a run informative is not the same as having had one |
| REQ-007 Agents never grade themselves | Phase 05 | Phase 06 (scorecards) | **Met (05-03)** — both clauses of the verification text hold, through two DIFFERENT mechanisms, mutated against each other in both directions. **Clause 1 (who calls):** `learning/scorecards.py` is the only module in the tree that writes `agent_scorecards` or `post_scores`, asserted by an AST scan over every package in `PRODUCTION_PACKAGES`. Postgres grants were ruled out by a measured fact rather than a preference — `db/client.py`'s pooled connection is the Supabase service role carrying `BYPASSRLS`, so RLS is *never evaluated*, and a second role would need its own connection in contradiction of D-05. The scan takes TWO rules: Rule W matches write statements in non-prose string literals (docstrings and `raise`/`assert` text are excluded so the module may NAME the tables in order to forbid them), and Rule D refuses composed SQL near either table, because `"INSERT INTO " + table` splits the verb from the table across AST nodes and no regex can see it. Teeth demonstrated over seven synthetic modules covering all four verbs, mixed case, embedded newlines and schema-qualified names; four read shapes asserted LEGAL so Phase 6's consumers are not driven around the scan. **Clause 2 (whose row):** `write_scorecard` raises `SelfAssessmentRefused` when the ROW's `agent_role` is Growth, keyed on the row and never on the caller — because when Growth grades Growth the caller IS the legitimate one, so a caller-identity check answers YES on exactly the call that must be refused. The test drives `scored_by=growth_analytics` deliberately, by direct call, the most privileged caller there is. **Independence proven:** disabling the refusal turned 3 clause-2 tests red and left the scan green; planting a second writer turned 1 test red and left all 36 refusal tests green. Roles validated against the roster's closed vocabulary BEFORE any SQL, asserted on the row count (moving the check after the INSERT still raises — 7 tests go red on the count, not on the raise). Re-scoring is refused rather than defaulted, deferred to Phase 6 explicitly. **NOT YET CALLED:** Phase 6 owns the measured scorer; the write path and its access control were built first so the rule is checkable from the first row ever written. **06-05 — THE CALLER LANDED, and the Growth row is a recorded absence rather than a silent skip.** `learning/agent_kpis.py::write_agent_scorecards_for_period` is the first production caller of the chokepoint 05-03 built ahead of it: per-agent rollups of `post_scores` attributed through the ROWS (`tactics.owner_agent` for the specialist, `strategies.created_by_agent` for the author), computed by deterministic arithmetic with no model call anywhere in the pipeline, written through `write_scorecard` and nothing else. `kpi_json`'s key set is a CLOSED vocabulary asserted exactly, so a `confidence` or `self_rating` field cannot arrive later by looking harmless beside the others, and the `verdict` column is written NULL because a verdict is a judgement and this module computes rollups. Growth is EXCLUDED and its absence is RETURNED in `AgentKPIRollup.unassessable` with the reason — not written through a second path, not filtered silently, not wrapped in an `except`; the test asserts the exclusion AND calls `write_scorecard` directly with Growth as the subject to prove the underlying refusal is still live, and mutation (h) removing the exclusion raised `SelfAssessmentRefused` out of the rollup. An empty observation window REFUSES rather than writing zeros (T-06-23, mutation (f) confirmed) — which is what every real call does today, because production holds zero `post_scores` rows. **STILL OPEN:** Growth's own oversight has to come from a mechanism that is not Growth. This system does not have one |
| REQ-011 Falsifiable strategy | Phase 05 | — | **Met (05-01)** — `agents/hypotheses.py` refuses all three narrative-only shapes (empty list, omitted key, prose string), each through a different Pydantic mechanism, and refuses a KPI outside the closed Literal or a threshold that is out of range or non-finite. Load-bearing at the seam and not only in isolation: an AST scan asserts `run_agent_stage` and `run_structured_call` are the ONLY two doors into a model from `strategy/`, and both validate internally, so no unvalidated object can reach the `strategies` INSERT. Proven in the LIVE path — a narrative-only answer dead-letters the cascade stage and writes no row. Mutation-verified; two mutations exposed weak tests and each got a new direct test |
| REQ-012 Exploration floor as calendar quota | Phase 05 | Phase 06 (entropy floor) | **Partial (05-02)** — the quota mechanism is built and mutation-proven, including the clause 05-01 could not reach: the slot COUNT is bound BEFORE any confidence value is consulted, and that ORDER is what the tests assert. A maximally confident bandit stub changes which combinations fill the slots and never how many exist; a **pure-reorder mutation** — the identical count, computed after the bandit — goes red on the order assertion while every numeric assertion stays green, which is the coincidence a band check alone cannot see. Structurally reinforced: `assign_attribute_combinations`, the only function the bandit is visible to, takes no floor and names neither `allocate_exploration_slots` nor `get_exploration_floor`. But `exploration_floor` is still **null** in `config/invariants.yaml`, the production resolver raises `InvariantNotSet`, and **no calendar has ever been built on the invariant path** — every test supplies 0.20 explicitly and says so. Built and proven under an explicit floor; NOT in force. Operator item: write a number in 0.15–0.25. **What the band bounds — ruled 2026-09-06, and it changes what this requirement's Verification line above should say.** `EXPLORATION_FLOOR_BAND` validates the INPUT floor; nothing bounded `ceil(slots × floor) / slots`, and measured across the whole legal input space (slots 1–21, floors 0.15/0.20/0.25) **26 of the 63 combinations put the resulting share above 25%** — at floor 0.20 that is 1, 2, 3, 6, 7 and 11 posts a week, and six posts a week is 33.3%. The ruling is that **the band bounds the floor an operator may set, not the resulting share**, because binding the share is arithmetically impossible: at 1, 2, 3 and 7 slots NO integer count lands inside [0.15, 0.25] at all (7 posts a week is daily posting), at floor 0.25 the share is in band only when slots is a multiple of 4, and where an output band IS satisfiable at a small volume — 6 slots at floor 0.20 — the only in-band count is 1, i.e. 16.7%, inside the band and **under the floor**, which is the starvation this requirement exists to forbid. So nothing is clamped and no band is widened; instead `exploration_share` and `minimum_slots_for_in_band_share` name the output guarantee (`floor ≤ share < floor + 1/slots`, in band from 8 posts/week at floor 0.15 and 12 at 0.20, never at 0.25), and `WeekCalendar.share_above_band` plus `share`/`share_above_band` on the `strategy.calendar_built` event record per week which side of the top it landed on — the consequence was previously visible nowhere. **OPEN, and not a code decision:** the Verification line above and ROADMAP criterion 3 both read as claims about the OUTPUT share and on this ruling their wording is wrong. Amending them is the owner's call and has NOT been made. Phase 06 adds the entropy floor and the real bandit |
| REQ-021 Pre-publish attribute tagging + decorrelation | Phase 05 | Phase 06 | **Partial (05-02)** — the tagging half holds unchanged from 05-01: every `content_items` row is written with its `content_attributes` row in ONE transaction, asserted by killing the write between the two halves and finding NEITHER, from a closed vocabulary the CHANNEL STRATEGY chose before any outcome was known. **The decorrelation half now holds too, at quarter scope.** 05-01's correlated round-robin is gone, replaced by a pairwise-balanced greedy design on a 13-week cycle: measured worst pair 0.027–0.072 Cramér's V over an aligned quarter across 4/7/10/14/21 posts per week. The scope is asserted in BOTH directions — one week measures 0.775 and a test requires it to, so the caveat cannot silently go stale — and a deliberately collapsed calendar (hook_type pinned to time_block, Brief §A5's own example) is reported at V = 1.0 with the offending pair named while the other 14 pairs stay clean. `strategy/correlation.py` provides the audit: hand-rolled Cramér's V (no scipy), 15 pairs, an explicit half-open window, per-pair evidence rather than a bool, and refusals rather than a confident 0.0 for degenerate tables. **The CEILING remains undefined and now refuses explicitly:** `pairwise_correlation_ceiling` ships null, `CorrelationCeilingNotConfigured` subclasses `InvariantNotSet`, and the 0.3 the research proposes is recorded as `[ASSUMED]` A1 in the invariants comment only — an AST scan forbids any correlation constant in `strategy/`. NOT in force until an operator sets it. **And the audit has ZERO production callers — this entry previously said "05-04 wires it", which was a forward reference 05-04 did not honour; withdrawn 2026-09-06 rather than deleted, because the gap is the point.** Grep for `audit_calendar_correlation` returns `strategy/correlation.py`, a docstring in `strategy/allocator.py` and test modules; no stage calls it, so nothing it measures reaches `pipeline_stages.output_json` and the control cannot fire. That is a WIRING gap and it is still open — no phase currently owns it. **What the fix pass DID close is 05-REVIEW WR-06, which was the third and worst reason**: the window pooled every channel of an asset (vocabularies are chosen independently per channel) and `contingency_table` was called with no declared levels, so the number the audit produced would not have been the number the criterion asks about even with a ceiling set and a caller wired. `audit_calendar_correlation` now requires `channel_id` and the channel's own `vocabulary`, neither defaulted; the window joins out to `strategies.channel_id` through the item's tactic; and out-of-vocabulary levels refuse instead of becoming new ones. Measured 2026-09-06: two disjoint-vocabulary channels of one asset, over an ALIGNED 13-week cycle, measure 0.015–0.033 per channel and **0.448–0.578 pooled on every one of the 15 pairs** — the pooled read is measuring that the asset has two channels, and it fails plausibly rather than obviously. Declaring the levels does not move an honest calendar's figures (identical to 1e-12 at 4/7/10/14/21 posts per week). **The BEFORE-PUBLISH half is now enforced structurally (05-03):** `publish.guard.AttributesNotSet` joins the D-41 `PublishRefused` family and `enforce_attributes_present` is called from ONE place — beside `enforce_publish_invariants` in `_publish_one_channel`, the single site both `ops/submit.py` entry points reach through `publish_item` — so a per-path copy cannot drift. **Existence is not completeness, and since 2026-09-06 the guard no longer confuses them (WR-05).** It was `SELECT 1`, which proves a row EXISTS and not that it is populated, and 05-VERIFICATION checked the schema behind it: all six categorical columns were NULLABLE in production, so an all-NULL row — a row that exists and says nothing — satisfied this requirement completely, with no second line of defence. Both writers happened to populate all six, so the invariant was held by two call sites' discipline, and `ops.submit` already refused to CREATE such a row, making the guard weaker than the only tool that wrote through it. Closed at BOTH tiers: the guard now reads the six columns (imported from `strategy.correlation.CATEGORICAL_COLUMNS`, so "tagged" means one column set at both ends of the requirement) and raises `AttributesPartial` naming the empty ones, blanks included; and **migration 011** makes the six NOT NULL plus one CHECK for non-blank. Free and measured before writing, not assumed — production was at 010 with `content_attributes` at 0 rows and 0 rows violating. The two tiers are deliberately independent and the guard is NOT redundant: the schema is one diff from being relaxed, which is precisely WR-05's own history, and a test proves the guard still refuses with the NOT NULL dropped by real DDL inside a transaction that unwinds. Read-only by contract: the only two outcomes are a complete pre-existing row or a refusal, and no repair path exists, because an inferred attribute row is indistinguishable IN THE TABLE from one chosen before the outcome was known, which is the exact confound this requirement exists to prevent. "Before or never" is a property of the schema rather than of the function: `content_attributes`' primary key IS `content_item_id`, so no `ON CONFLICT DO UPDATE` shape lets a late write masquerade as an on-time one. Refusal fires BEFORE any connector call, enforced by a fake whose `publish` method fails the test if reached, and the ORDER is asserted on the legitimate path (`invariants -> attributes -> upload -> platform`). **The WIRING itself is mutation-proven:** deleting the call left all 21 unit tests green and turned 5 red. Consequence handled rather than deferred — `run_submit` creates the item it publishes, so it now REQUIRES the six categorical columns (imported from `strategy.correlation.CATEGORICAL_COLUMNS`, the same six the audit reads and refuses NULLs in) and writes them in the item's own transaction; refused before the `content_items` INSERT so an incomplete submit leaves no orphan. CLI: `--attr NAME=VALUE`, repeatable, refusing a repeat rather than taking the last |
| REQ-004 Maturation window enforced | Phase 06 | — | **Met (06-01)** — both clauses of the verification text hold. `learning.scoring.score_publication` raises the typed `NotYetMatured` **before any read of the comparison set and before any write**, so there is no path on which a provisional number becomes a row; the refusal names the platform, the window and the age. The window is `MATURATION_DAYS[platform]` IMPORTED from `metrics/collector.py`, never restated — a second copy is how the collector's polling cadence and the scorer's gate drift into disagreeing about when a post is done. The safety-pull clause is proven on the SAME day-2 row: the `publications` state change lands while `post_scores` stays empty, and `publications.status` remains `'published'` (REQ-001 — a metrics decision may not edit the publish path's idempotency vocabulary). Mutation (a) — the refusal disabled — turned 4 tests red, two of them on *DID NOT RAISE NotYetMatured*, while every matured-path scoring test stayed green. **Proven against CONSTRUCTED rows:** production holds zero `metrics_timeseries` and zero `post_scores` rows, so what is demonstrated is the gate, not a scored post. The gate is the requirement
| REQ-005 Evidence threshold before change | Phase 06 | Phase 06 (06-02) | **Partial (06-02)** — both verification clauses hold as MECHANISM and the requirement itself cannot be met until an operator writes a number. **Done, behavioural clause:** below the threshold `evidence_verdict` returns `threshold_met=False` and `.require()` raises `EvidenceInsufficient` naming the observed half-width, the target and `n_obs`; above it with real own evidence it clears. "A single bad post never triggers a rewrite" is proven in BOTH directions — one disaster does not withdraw a threshold already met, and one great post does not carry an un-evidenced attribute over it. **Done, structural clause ('derived from observed variance, not read from a constant'):** the threshold is a credible-interval half-width STOPPING RULE, so `n*` falls out of the series. Measured on constructed series at a test-scoped (0.9, 0.15): a zero-variance series crosses at **n = 8**, a coin-flip series at **n = 28**. The inequality between those two IS the derived-ness, asserted directly rather than by reading the formula. An AST scan forbids EVERY non-structural numeric literal in `learning/evidence.py` (0, 1 and 2 whitelisted by value, module level included — which is why the provenance audit uses `math.isclose` rather than a tolerance constant), with a teeth test planting 20/25/30/8/0.8/1e-9/-5 in four shapes and a planted-function test proving the scan's scope comes from the parsed FILE rather than a maintained list of names. Mutation (a) is the proof it earns its place: replacing the rule with `n_obs >= 8` left **28 of 30 tests green** and was caught by the scan alone. **Beyond the verification text:** the gate does not accept a `PosteriorRecord` at all — it takes `OwnEvidence`, which carries no blended alpha/beta in any form and is constructible only by `own_evidence()` behind a construction token, so a competitor-seeded prior reaching the gate is a TypeError rather than a plausible wrong answer. The subtraction and its provenance audit live in the same function, so mutation (b) fails LOUDLY (`EvidenceProvenanceBroken`, naming the 18.0 own-evidence mass against `n_obs=0`) instead of silently clearing. `get_evidence_precision` is proven by a disk-derived AST scan over every production package to have EXACTLY ONE caller in the tree. **NOT complete:** `evidence_thresholds` is `{}` on disk, so the production path raises `EvidencePrecisionNotSet` — the rule refuses rather than answering, which is the safe direction but is not the requirement met. No promotion path consults the verdict yet; 06-04 owns that, and REQ-023's symmetry check will assert promotion and demotion both import the one `evidence_verdict` symbol. The CI-half-width formulation is 06-RESEARCH's `[ASSUMED]` A1 and needs operator confirmation — the brief states the property and gives no method. Operator items: confirm the rule, write the per-KPI precision targets. Everything above is proven against CONSTRUCTED series; `posteriors` holds zero rows in production. **06-05 — the threshold is now CONSULTED BY A SCHEDULED PATH, and proven load-bearing in both directions.** `orchestrator/stages/learning_stage.run_promotion` is the first production caller of the gate. The decisive measurement is mutation (i): removing both halves of `_cleared_verdict` made PURE NOISE promote on all three named seeds, so the refusals this phase records are the threshold refusing rather than a fixture that could never have promoted. The stage reads NEITHER governance getter — `resolve_promotion_governance` returns `(None, None)` and `promote_challenger` resolves both at their canonical sites, which is how `get_evidence_precision` still has exactly one caller in production after a draft that had two. `evidence_thresholds` remains `{}` so the production path refuses; every proof supplied `(0.9, 0.15)` explicitly |
| REQ-006 Learnings are posteriors | Phase 06 | Phase 06 (06-04 promotion) | **Partial (06-01)** — the representation is complete and the enforcement is STRONGER than the verification text asks for, but the requirement's own 'rule in force' half cannot answer today. **Done:** migration 014 makes `posterior_prob`, `ci_low` and `ci_high` NOT NULL (migration 002 shipped all three nullable, so the requirement was held by intention alone), proven by executing a violating INSERT inside a rolled-back transaction rather than by reading the DDL; `read_playbook_entries` returns frozen `PlaybookEntry` objects and nothing else, with neither `__bool__` nor `__len__`, asserted on the CLASS; a 0.62-posterior entry renders through `render_for_agent_context` labelled `HYPOTHESIS UNDER TEST` with its CI, `n_obs` and `evidence_source` inline. **And beyond the text:** an AST Rule R forbids a STATISTICAL READ of `playbook`/`posteriors` outside the two accessor modules, because a typed object nothing is forced to use guarantees nothing — the concrete unguarded path is a later `SELECT posterior_prob` reaching a caller who writes `if row.posterior_prob:`, where a legitimate 0.0 (a real, strongly-held belief that the attribute does NOT work) reads as 'no belief at all'. Rule R's limit is pinned by its own test: `SELECT count(*)` and `SELECT id` do not fire. **NOT complete:** `playbook_rule_threshold` is null, so `PlaybookEntry.is_a_rule_in_force` RAISES rather than answering — the '~80%' line is refused, not implemented, and no belief can be in force under a bar nobody set. That is the correct direction (the failure a default would cause is a hypothesis behaving like a rule) but it is not the requirement met. Operator item: write the number. 06-04 owns the promotion path that consults it. Everything above is proven against CONSTRUCTED rows — `playbook` holds zero rows in production. **06-05 — the bar is reached by a scheduled path and still refuses.** The promotion stage hands `support_threshold=None` to `promote_challenger`, which resolves it from `get_playbook_rule_threshold`; `playbook_rule_threshold` is null so it raises, the stage records the refusal by exception type carrying the getter's own message, and the run COMPLETES. Worth recording precisely: in production the FIRST refusal is `EvidencePrecisionNotSet` and this bar is NEVER REACHED, because `_cleared_verdict` asks for sufficiency before support. Both are covered independently by the executable inventory in `tests/test_learning_cycle.py::PHASE_6_REFUSALS` |
| REQ-019 Composite objective guardrails | Phase 06 | Phase 06 (06-02) | **Partial (06-02)** — all three verification clauses hold; one INPUT to the requirement does not exist and was deliberately not invented. **Done, clause 1 (a safety-gate failure removes a post from the reward pool entirely):** `score_publication` READS Phase 3's verdict off the selected `content_variants.qa_json` — `GATE_ORDER` and `COMPLIANCE_KEY` both IMPORTED, so a sixth gate added upstream is covered the day it exists — and raises `SafetyExcluded` BEFORE REQ-004's gate and before any metric is touched. Afterwards there is NO `post_scores` row, not a smaller one, and the exclusion is evented with the failing gate named. Excluded even while unmatured: waiting ten days changes nothing about a failed gate and a deferral is a row that comes back. The asymmetry with `qa_gates.all_passed` is deliberate and pinned by its own test — a MISSING verdict is not a failure here, because treating absence as failure would silently drain the pool of every pre-Phase-3 publication. **Done, clause 2 (a high-engagement post with a negative-signal flag does not reinforce its attributes):** the veto sits at the fold, removes flagged rows ENTIRELY (before winsorization, so a vetoed spike cannot even set the cap), and is asserted on POSTERIOR DELTAS rather than pool membership — folding the clean posts alone yields byte-identical alpha/beta/n_obs to folding them beside the vetoed one. Mutation (c), a 0.5 down-weight, turned both tests red on the deltas (alpha 4→5, n_obs 3→4), which a count-only assertion would have missed. **Done, clause 3 (reward winsorization applied before posterior update):** `fold_scored_publications` takes both the winsorize and update seams injectable, so a test records the ORDER rather than inferring it (`test_generation_cost_ledger`'s outbox technique). What it buys is arithmetic: 95 constructed body posts at 0.10 and 5 spikes at 0.99, the brief's 5% band `[E]` caps the spikes into the body, they stop counting as successes, and alpha stays at 1.0 where an update reading the raw series would have folded in five. Mutation (d) turned the ordering test red on the recorded call list and the arithmetic test red at 0.99 vs 0.10. **NOT complete — and this is the honest half:** `negative_signal_flag` HAS NO SOURCE. Zernio's documented analytics (`impressions, reach, likes, comments, shares, saves, clicks, views, engagementRate, lastUpdated` + Instagram's `follows, reposts, reels_skip_rate, ig_reels_avg_watch_time, ig_reels_video_view_total_time`) contain no unfollow count, no "see less often" signal, no sentiment ratio and no report count — the four signals the requirement names. So this ships the TYPED ABSENCE (D-45's precedent): `negative_signal_unmeasurable=true` on every scored row, surfaced in the stage output, with NO PROXY substituted. 06-RESEARCH A6's Haiku-classified comment-sentiment substitute is an OPERATOR DECISION — adopting it here would encode an unvalidated `[M]` correlation directly into the reward function that decides what the whole system optimizes toward. A regression test now FAILS if a negative-signal field ever appears in the provider's captured field list, so the gap is revisited deliberately rather than closed by a schema change nobody noticed. Every proof runs on CONSTRUCTED rows. **A SECOND SOURCE WAS PROPOSED AND WITHDRAWN, 2026-09-07.** Claude suggested reading the signal direct from Meta's Page Insights instead of through the bridge, on the strength of the metric names `hide_clicks`, `hide_all_clicks`, `report_spam_clicks`, `unlike_page_clicks`, and described it as "almost certainly" available. The operator approved that route on that advice; verification against primary documentation then showed the claim was FALSE for the current API, and it was withdrawn before any connector was planned. `[V]`, fetched direct: those four names survive on the live Graph API reference ONLY as an orphaned subsection describing breakdowns for a metric that has no table entry anywhere on the page -- documentation cruft from a removed feature, which is exactly why the claim looked checkable and was not. Instagram has NO equivalent, confirmed against the live IG media-insights list rather than merely not found; the nearest thing, `reels_skip_rate`, is Reels-only and a weak proxy by Meta's own description. Meta's deprecated-metrics tracker covers 100+ names across three waves (2024-2025) and does not name the negative-feedback metrics at all, so they were pulled in an earlier purge predating it -- exact date UNVERIFIED, absence today is not. Building the connector would have meant coding against a 400 on every call. Candidate directions for a LATER research pass, none verified and none a decision: `follows_and_unfollows` (IG, still live, but account-level so per-post attribution is the open problem), comment-sentiment classification (a live capability, and the proxy this row already refuses), and engagement-shape anomalies computed from metrics that do still exist |
| REQ-020 Percentile scoring + breakout rate | Phase 06 | Phase 06 (06-02) | **PARTIAL — downgraded from COMPLETE on 2026-09-07 (06-REVIEW WR-02).** Two of the three verification clauses hold. **The third — "a channel's tier reclassification changes its benchmark" — is UNREACHABLE IN PRODUCTION and the COMPLETE marking hid that behind a test.** `retier_channel` has ZERO production call sites (`grep` outside `tests/` returns only its own `def` and `__all__`), so `channels.follower_tier` is never written and `tier_benchmark_channels` always takes its "no follower_tier" degradation — every `Benchmark` this system produces is permanently `own_channel`. The clause is proven only where a TEST supplies the follower count, and no caller can supply one because no follower count exists anywhere in this system: not in the schema, not in any connector, not in any metrics field. That absence was already recorded honestly in the caveats below; what was wrong was the word COMPLETE over a clause whose production path cannot run. To close it: a follower-count source first, then `account_tier_boundaries` (still null and still refusing), then a caller. Everything below stands as written. **Prior claim (06-02):** all three verification clauses now hold. **Closed by 06-02:** `breakout` rate is computed as its own reported figure beside the median composite (`ChannelScoreboard`), proven by two CONSTRUCTED channels with an IDENTICAL central metric and different rates — if the two were blended the channels would be indistinguishable, and they are not; a channel's tier reclassification CHANGES ITS BENCHMARK, proven by growing one channel across a boundary and watching the comparison set move from its micro-mates to its mid-mates; engagement rate is REACH-BASED wherever reach exists and falls back to impressions with the basis LABELLED on the record, because reach- and impressions-based rates are different statistics and an unlabelled switch is a step change nobody could later attribute. A benchmark with too few tier-mates degrades to the own-channel percentile WITH THE REASON on the record — never a silent cross-tier comparison. `percentile_rank` deliberately stays same-channel per this requirement's own verification text; the tier figure is a separate `Benchmark` record, because 'how did this do for us' and 'how did this do for accounts our size' are different questions. Mutation (e) — silently reusing the previous tier when the boundaries are unset — turned the `TierBoundariesNotSet` refusal test red. **Caveats that stand and are not defects:** `account_tier_boundaries` ships NULL so the production tier path REFUSES (every published nano/micro/macro table is unsourced agency prose); NO FOLLOWER COUNT EXISTS anywhere in this system — checked across the schema, every connector and every metrics field — so `retier_channel` takes the count from its CALLER rather than inventing a source, recorded as a typed absence beside the negative-signal one; and `CENTRAL_METRIC_BY_PLATFORM` remains `[UNVERIFIED]` against live payloads, surfacing a mismatch as a growing deferral count rather than a silent zero. **Prior (06-01)** — the scoring core is built and bounded; two of the three verification clauses hold and the third is refused rather than approximated. **Done:** `percentile_rank` is computed against same-channel, same-`kind` trailing history, the window IMPORTED as `metrics.collector.RETENTION_DAYS` rather than a restated 90; counts are log-transformed BEFORE the percentile step (the order is the bound argument — the percentile of a log-transformed value is still a percentile) and the property is asserted rather than the source inspected; winsorization is enforced inside the brief's 1–5% band `[E]` and is a documented no-op at small n, because trimming 5% of three posts cannot be done and always capping the maximum would delete the most informative observation in a thin window; `breakout` is tracked separately from the central metric at the 90th percentile of trailing history. `composite_score` is a weighted AVERAGE of `[0,1]` inputs with the bound checked as a TYPED refusal (`CompositeOutOfRange`, never a bare `assert`, which `python -O` strips) — `agents.hypotheses.THRESHOLD_RANGE` pins this column to `[0,1]` as a cross-phase contract, so an out-of-range composite would dead-letter every Phase 5 cascade evaluating a `composite_score` hypothesis. Mutation (b), an unbounded sum, turned the range test red and failed the tracer stage rather than writing the row. **NOT done:** the third clause — 'a channel's tier reclassification changes its benchmark' — has no implementation, because `account_tier_boundaries` ships null and refuses: every published nano/micro/macro follower table is unsourced marketing prose differing by an order of magnitude between sources, so the numbers are the operator's. Reach-based engagement rate is also unbuilt (06-02 owns it), and `CENTRAL_METRIC_BY_PLATFORM` is `[UNVERIFIED]` against live payloads — production holds zero `metrics_timeseries` rows, so no row has ever confirmed the metric names. A mismatch surfaces as a growing deferral count, loudly, not as a silent zero |
| REQ-022 Hierarchical pooling | Phase 06 | Phase 06 (06-03) | **Partial (06-03)** — the MECHANISM is complete and proven; the LIVE half cannot be answered today and is deferred as a refusal rather than left implied. **Done:** `learning.posteriors.shrunk_rate` implements `w*raw + (1-w)*pool` with `w = n/(n+k)` over `channel -> platform -> global`, walking to the first POPULATED parent because `posteriors` has no platform-scoped writer yet. Both verification clauses hold at THIS REQUIREMENT'S OWN n=12 example against CONSTRUCTED rows: a 12-observation channel lands strictly between its raw rate and the pool, and a channel with 200 consistent contrary observations stays at exactly `(1-w)*|raw-pool|` from its own rate — asserted as an equality, not as a chosen tolerance, because a shrinkage that always pulled toward the pool would satisfy clause one and destroy the requirement. The formula is pinned at three points (w=0 at n=0, w=0.5 at n=k, monotone in n); the midpoint alone was proven insufficient — an inverted weight satisfies it. `w` reads OWN `n_obs` only, so a competitor-seeded parent moves where the pool STARTS and leaves a thin channel's weight bit-identical. Degenerate input refuses by name (`PoolingUnmeasurable`) for a missing child, a missing parent at every scope, and both sides at n_obs=0. **NOT complete:** `pooling_shrinkage_k` is null, so the production path RAISES `ShrinkageStrengthNotSet` and every pooled rate in this repository came from an explicitly-supplied k. And the live proof needs two real channels with matured, scored posts for the same attribute — production has one asset, two channels, ZERO matured posts, and `posteriors` has no channel column, so a channel-scoped belief has nowhere to record which channel it is about. Two operator items: write k (06-RESEARCH A2 recommends REQ-005's own threshold figure, `[ASSUMED]`), and the volume. |
| REQ-023 Symmetric promotion/demotion + rollback | Phase 06 | Phase 06 (06-04) | **Partial (06-04)** — three of the four verification clauses hold as MECHANISM against CONSTRUCTED rows; the fourth needs data that does not exist. **Done, clause 1 (promotion and demotion read the same threshold):** asserted STRUCTURALLY, not by two numbers agreeing — `strategy/promotion.py` reaches `learning.evidence.evidence_verdict` through exactly ONE call site (`_cleared_verdict`), AST-checked for the import source and the call count, and at runtime by patching the module's binding to a sentinel that BOTH directions must raise. Mutation (b) — give demotion its own inline threshold EQUAL IN VALUE — turned both structural tests red while **every behavioural demotion test stayed green**, which is the entire argument for asserting the import. **A SECOND NUMBER WAS FOUND MISSING AND ADDED:** `evidence_verdict` is a credible-interval WIDTH rule and is blind to DIRECTION — 60 held-out posts that consistently FAILED give half-width 0.0235, identical to 60 that succeeded, so a gate on sufficiency alone would have adopted a change its own held-out data had just refuted, with a clean audit trail. `get_playbook_rule_threshold` (REQ-006's ~80% line, already null and fail-closed) is now the support half: promote requires `posterior >= bar`, demote requires `< bar` — SAME bar, opposite sides, resolved at one place. Demotion inherits the sufficiency half too, so a single bad month cannot withdraw a strategy. **Done, clause 2 (validation set disjoint from the motivating set):** refused BY NAME on a SINGLE shared publication id, before any evidence math runs (proven by a recorder that sees zero calls), and never deduplicated silently. Which set decided is a recorded ARGUMENT, not an intention: the gate takes an `evidence_for` seam and is handed the held-out ids alone. The sets are sized so the UNION gives the OPPOSITE answer (holdout 6S+6F → half-width 0.2130, refuses; union with 24 successes → 0.1014 and posterior 0.8158, clears), so mutation (d) is visible rather than inferred — it turned 4 tests red. **Done, clause 3 (rollback restores the prior version without regenerating it):** the ROUTE is asserted, not just the values — a `StatementRecorder` proves no statement touches `posteriors`, `playbook`, `post_scores` or `metrics_timeseries`, that there are exactly two CAS'd UPDATEs against `strategies`, and that the event is written AFTER both rowcounts. `posteriors`/`playbook` counts are identical before and after, and the module imports neither `statistics` nor `math` so nothing is in scope to compute with. Mutation (c) turned the route and count tests red **while the values-only test stayed green** — a rollback that re-derives lands on the same rows. `strategies.status`'s `'rolled_back'`, unused since migration 002, finally has its writer. **Done, clause 4 (rollback frequency recorded):** `rollback_rate` reports rollbacks over promotions from `events`, with the counts travelling beside the rate, and raises `RollbackRateUnmeasurable` on zero promotions rather than returning a confident `0.0` — the requirement is read in the direction where a LOW number is the alarming one ("near-zero means the bar is too high to ever learn"). **Beyond the verification text:** multiple challengers survive one of them being promoted (the GEPA frontier property, asserted at the status level); promotion is a SEPARATE door from `activate_strategy` rather than a weakening of it, refusing with `no_incumbent` and naming the bootstrap path, so the two partition the space and `strategy/cascade.py` is unmodified; and a MUTATION SURVIVOR was found and closed — discarding the CAS rowcount (UF-2 verbatim, threat T-06-19) left ALL 59 tests green because the route test asserted the PREDICATE was present and nothing asserted the ROWCOUNT was consulted, now covered by a `LosesTheRace` proxy that manufactures a zero-rowcount race and requires both a `lost_race` refusal AND no event written. **NOT complete:** `playbook_rule_threshold` and `evidence_thresholds` are both null on disk, so BOTH directions RAISE on the production path — the gate refuses rather than answering, which is the safe direction and is not the requirement met. And no strategy has ever been promoted: production holds zero `post_scores` rows, so no held-out set of real publications exists and criterion 1's full sentence (a REAL change from MEASURED KPI data) is deferred to live cycles. Nothing is wired to a scheduled caller; 06-05 owns that. Operator items: write the two numbers, and accumulate matured scored posts. **06-05 — the mechanism now runs END TO END through the state machine, on a held-out set the PRODUCTION path computes.** A constructed real effect drives `create_run`/`resume_run` through all four learning stages, clears both halves of the gate, supersedes its incumbent with `parent_version_id` chained, and is then rolled back with the incumbent restored — every transition read from the database. THE SPLIT IS TEMPORAL and disjoint BY CONSTRUCTION: `_temporal_split` cuts at the challenger's own `created_at` against each score's `matured_at`, so every held-out post matured after the challenger row existed and could not have informed it. A random 70/30 partition satisfies the WORD 'disjoint' while letting the same month sit on both sides, and nothing downstream could tell. Mutation (b) inverting the split and mutation (c) validating on the UNION each turned the promotion red. A rollback is deliberately NOT driven from the scheduled job — it is ungated by both the evidence bar and the freeze, which makes it an operator's decision. **STILL PARTIAL for 06-04's reason, unchanged:** no real promotion has happened, so `rollback_rate` has never been computed over a non-empty window |
| REQ-024 Platform step-change freeze | Phase 06 | Phase 06 (06-04) | **Partial (06-04)** — the MECHANISM is complete and mutation-proven; the live form of the second clause needs a business decision, not more code. **Done, clause 1 (injected step-change blocks updates for the defined window):** `learning/step_change.py` tracks each channel's own 30-day rolling median, dates a SUSTAINED departure beyond the operator's multiplier, and `record_freeze`/`active_freeze` hold the state on `strategy_freezes` (migration 014) where `released_at IS NULL` IS the active predicate. A constructed 60% break at day 60 of a 90-day series is detected at/after day 60 — never before, because a rolling median cannot move on the day the level does — while an unbroken sibling series on another channel is NOT flagged. `promote_challenger` and `demote_strategy` both consult `active_freeze` FIRST, before any evidence is computed, so a platform-derived number never even reaches the verdict; proven by a recorder seeing zero calls to the evidence seam under a freeze. Expiry is CALENDAR MONTHS from `detected_at` (RESEARCH A7, D-45's unit lesson), asserted on BOTH sides of the boundary, and `freeze_cycles` is copied onto the ROW at detection time so a later operator change cannot retroactively re-window a freeze already in force. Mutation (a) — delete the consultation from promotion only — turned 3 wiring tests red while every promotion UNIT test and the demotion freeze test stayed green; mutation (e) — treat a null `released_at` as released — turned 8 red across both files. **Done, clause 2 (correlated cross-asset drop classified platform-side) AT THE MECHANISM LEVEL:** breaks within one detection run are grouped by (platform, direction) and a group spanning TWO OR MORE DISTINCT ASSETS classifies `platform_wide`. The asset boundary is the whole rule and is asserted where deleting it would otherwise be invisible: two channels of ONE asset dropping together classify `channel`, because one brand's bad month is a CONTENT result and excusing it as a platform shift would hide exactly what the loop exists to find. Mutation (f), counting channels instead of assets, turned precisely that one test red. A drop and a rise are not one event however simultaneous. **A MEASURED CORRECTION worth carrying:** the first implementation took the baseline SPREAD from the rolling medians themselves. Consecutive 30-day windows share 29 days, so their MAD collapses (2.99 vs 31.91 from daily values) and measures how far the WINDOW slid rather than how much the channel varies — ordinary ±6% noise read as a 4.40-MAD break and froze a healthy channel. Caught by the suite on its first run. The recent LEVEL is still a 30-day rolling median; the REFERENCE is the baseline period's day-to-day variability. One test runs the SAME series at two multipliers derived from its own departure, so the sensitivity is proven load-bearing rather than decorative. **NOT complete:** `step_change_sensitivity` and `step_change_freeze_cycles` are BOTH null on disk and both RAISE on the production path — 06-RESEARCH searched the whole tree and found criterion 7's "the defined window" defined nowhere, and nothing here invented one. The LIVE form of the cross-asset clause needs at least two REAL independent assets on the same platform; production has exactly one (`ginrummysuper`; `uat-brand` is a test fixture), which per 06-RESEARCH is a business decision and is logged as an operator dependency. Every series in this requirement's tests was written by the test — production holds zero `metrics_timeseries` rows and **no real platform shift has ever been observed by this system**. The detector has no scheduled caller and nothing releases a freeze; 06-05 owns the wiring. The detection RULE is `[ASSUMED]`: REQ-024 states the property and specifies no method, and neither does the brief. **06-05 — the detector has a scheduled caller, and the cross-asset clause was one mutation away from being dead code.** `run_stepcheck` drives `detect_step_changes`/`record_freeze` over every channel with enough series, and the freeze it writes is consulted by the SAME run's promotion stage — asserted across the state-machine seam, not in a unit test. **THE FINDING:** the stage makes ONE detection call per PLATFORM across EVERY asset, and that batching is the entire reason the cross-asset clause can fire, because `_classify` compares whatever one run was handed. Replacing it with a per-channel loop left 13 of 14 tests in the file GREEN — including the freeze test, which asserts `classification == 'channel'` on a single-asset break and is satisfied by exactly what the mutated body produces, and 06-04's unit tests of `_classify`, which hand it a list directly and never ask who built it. Closed with a NEW test driving two constructed assets breaking together through one run. **Two open consequences named rather than hidden:** a second break inside a live window does not extend it (the already-frozen skip is the stage's only crash-idempotency defence), and nothing releases a freeze — expiry is the only exit. Both governance numbers remain null, so nothing is judged and nothing is frozen in production |
| REQ-028 Autonomy graduation in code | Phase 07 | Phase 07 (07-02) | **Partial (07-02)** — the STATE MACHINE is complete in both directions and per-channel (D-58); what is missing is one caller, and it is named rather than hidden. **Done, promotion:** `ops/graduation.py::evaluate_promotion` applies BOTH floors — quality-gate pass rate and human-approval rate — across the trailing `min_cycles` window from `channel_cycle_history`, one batched query. Each half failing alone is pinned by its own test, and the approval-rate floor is proven able to FAIL: a window built from `publications` alone reports 1.0 forever (every publication exists because a human approved it), so the window counts rejections too, under the same attribution `demote` uses. **Done, demotion:** immediate, unconditional, idempotent, per channel, on a safety-gate refusal or a manual rejection — driven through the REAL `submit_variant` and `approve_and_begin` paths, not by calling `demote` in a test. The refusal behaviour is unchanged; demotion is an added side effect. Silence is deliberately NOT a rejection. `demote` reads no config, so an unset bar cannot block a pull-back. **Done, unreachable by any agent:** the three thresholds live in `config/invariants.yaml`, denied by the EXISTING REQ-008 hook and harness deny rules with no new enforcement written — proven by a realistic "raise my own bar" payload denied across Write/Edit/MultiEdit, a non-vacuity test tying the clause to the file the hook actually protects, an AST scan asserting `ops/graduation.py` hardcodes none of the three, and a scan asserting the getter has exactly two readers. **Done, storage:** migration 017 adds the CHECK constraint, DEFAULT `'gated'` and the NULL backfill migration 002's own comment named Phase 7 as owner of — applied to the TEST database only; production remains at 013. **NOT complete:** all three thresholds are null on disk (D-54, one real post published, no cohort to calibrate against), `review_channel` has no scheduled caller, and an `unattended` channel currently does not publish at all — `_approval_states` filters it out and nothing auto-finalizes it, which is fail-closed but means promotion has no functional effect yet. Both gaps are `.planning/WINDOWS.md` #45 and #46; 07-06 owns the wiring. **Amended per-asset → per-channel (D-58)** — see the requirement text above |

### REQ-009 status detail (2026-08-24)

Deliberately **not** marked complete. Three of its four clauses are built and tested in Phase 1;
the fourth cannot be satisfied here at all, and marking the whole requirement done would hide that.

| Clause | Status |
|---|---|
| A guard checks the rolling sum before launching any stage and refuses past the cap | **Done** (01-03). Wired into `resume_run` before `claim_stage`. Tested at, over and under the cap, and mutation-tested: making an unconfigured cap permit rather than refuse fails 4 tests. |
| `max_budget_usd` on every SDK query | **Done** (01-05). Enforced at the single `ClaudeAgentOptions` construction site; a zero or negative value is rejected. |
| `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH` and `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS` set at process start | **Done** (01-05). |
| **Every LLM and generation call writes to `cost_ledger` tagged by asset and agent role** | **NOT DONE, and not doable in Phase 1.** There are no LLM or generation call sites yet — agents arrive in Phase 5, generation in Phase 3. |

The honest consequence: **the guard currently protects an empty table.** It will refuse correctly the
moment rows exist, and the refusal logic is proven — but nothing writes to `cost_ledger` yet, so
today it can never fire in production. The circuit breaker is installed and wired; no current flows
through it.

This must be closed in Phase 3 (generation costs) and Phase 5 (LLM costs), and the closing work is
not a new mechanism — it is calling the existing ledger writer from the new call sites. A future
phase that adds a paid call without writing to `cost_ledger` silently defeats REQ-009, so each of
those phases should carry a test asserting its own call sites do write.

**Coverage:**

- v1 requirements: 32 total
- Mapped to phases: 32
- Unmapped: 0 ✓
- Seed requirements REQ-001 … REQ-012 present with exact IDs: ✓

---
*Requirements defined: 2026-08-24*
*Last updated: 2026-08-24 after initialization*
