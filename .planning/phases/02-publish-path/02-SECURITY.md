---
phase: 02
slug: publish-path
status: verified
# threats_open = count of OPEN threats at or above workflow.security_block_on (high). See
# "Deferred Verifications" below: three CLOSED entries rest on evidence weaker than live
# observation, and are recorded there rather than silently folded into this zero.
threats_open: 0
asvs_level: 1
created: 2026-08-31
---

# Phase 02 — Security

> Per-phase security contract: threat register, accepted risks, and audit trail.

Register authored at PLAN time across all eight plans (`register_authored_at_plan_time:
true`), so this audit **verified that each mitigation exists in the implementation** rather
than scanning for new threats. Verdict `## SECURED`, 20/20 closed, `threats_open: 0`.

**Read "Deferred Verifications" before treating this file as a clean bill of health.** Three
threats are closed on evidence that is sound but not yet live, and one control is procedural
rather than enforced in code. Recording them here is the point: a `threats_open: 0` that
quietly absorbed them would be the same failure this project's evidence discipline exists to
prevent.

---

## Trust Boundaries

| Boundary | Description | Data Crossing |
|----------|-------------|---------------|
| orchestrator → Zernio (bridge provider) | Outbound publish crosses to an untrusted third party; responses may lie (200 with a missing id) | Caption, media URL, AI-disclosure flag, account id |
| orchestrator → TikTok (direct OAuth track) | Token refresh and rotation against a live platform | Refresh/access tokens, client key + secret |
| Telegram → orchestrator | Inbound approval callbacks arrive from ANY chat the bot is in | Approve/reject decisions on real publishes |
| orchestrator → Supabase Storage | Asset bytes leave the machine to a PUBLIC bucket | Rendered media, world-readable by URL |
| orchestrator → Supabase Postgres | System of record over the network | Publication ledger, tokens' fingerprints, probes |
| agent/tool surface → `capability_probes` | Gate state that decides what may publish | Probe rows that unlock disclosure/visibility gates |

---

## Threat Register

| Threat ID | Category | Component | Severity | Disposition | Mitigation | Status |
|-----------|----------|-----------|----------|-------------|------------|--------|
| T-02-01 | Tampering/Repudiation | Double-publish under retry/crash | high | mitigate | Approval + outbox markers in one transaction (`publish/orchestrator.py:286-308`); guard pre-check (`publish/guard.py:483-510`); `idempotency_key TEXT NOT NULL UNIQUE` (`db/migrations/002_full_schema.sql:433`) | closed |
| T-02-02 | Tampering | 200 response with the post id missing (partial write) | medium | mitigate | Single derivation `connectors.ports.extract_post_id`, used by both call sites (`publish/orchestrator.py:746-763`, `connectors/zernio_client.py:770-784`) after the WR-09 collapse | closed |
| T-02-03 | Spoofing (platform behavior) | Silent-private post accepted as public | high | mitigate | `VisibilityNotProbed` / SELF_ONLY pin (`publish/guard.py:601-657`); confirmed still armed — no `(tiktok, public_visibility)` probe row exists | closed — see DV-2 |
| T-02-04 | Information Disclosure | Token in exception text or httpx INFO logs | high | mitigate | httpx redacting filter (`notify/telegram.py:99-154`); scrubbed `from None` raises (`:271-282`, `connectors/zernio_client.py:576-616`); SHA-256 fingerprints only (`connectors/tiktok_oauth.py:273-283`); key fetched at call time, never echoed (`publish/upload.py:108-131`) | closed |
| T-02-05 | Elevation of Privilege | Vendor SDK smuggling engagement-capable methods into the process | high | mitigate | Hand-written client with exactly three request surfaces (D-33); AST tripwire plus negative control (`tests/test_permission_discipline.py:731-777`, `:780-847`) | closed |
| T-02-06 | Information Disclosure | Public, permanent, UUID-keyed asset URLs | low | **accept** | D-35 accepts explicitly; documented at `02-CONTEXT.md:99-102` and restated at `publish/upload.py:81-85` | closed (accepted) |
| T-02-07 | Tampering | Facebook link post slipping through the bridge | medium | mitigate | Build-time rejection (`connectors/payload_builders.py:463-495`); real-path spy test `test_facebook_link_post_refused_on_production_path` | closed |
| T-02-08 | Spoofing | Telegram approval callback from a non-operator chat | high | mitigate | `from_operator()` gate on every acted-on update (`notify/telegram.py:371-387`, applied at `publish/orchestrator.py:201-210`); ignored callbacks logged, not silently dropped | closed |
| T-02-09 | DoS/Repudiation | Rotation crash window → silent token lockout | high | mitigate | `begin_intent` before POST, `clear_intent` after persist (`connectors/tiktok_oauth.py:705-763`); `recover()` (`:767-826`) | closed — **see DV-1** |
| T-02-10 | DoS | Rate-limit discovery via blind 429s | medium | mitigate | `RateLimited`/`retry_after` honored, cycle stops (`metrics/collector.py:499-515`); proactive stop on exhausted `X-RateLimit-Remaining` (D-45) | closed |
| T-02-11 | Spoofing | Authorization-code interception on redirect | medium | mitigate | HTTPS-only static redirect (`connectors/tiktok_oauth.py:159`); `state` generated and compared in-process (`:1063`, `:1086-1102`) | closed — see DV-3 |
| T-02-12 | Repudiation | Undisclosed publish where the disclosure path is unobserved | high | mitigate | `DisclosureNotProbed` gates every Facebook media type (`publish/guard.py:659-700`); Facebook is structurally unpublishable through the provider (`WINDOWS #17`) — a recorded absence, not an open threat | closed |
| T-02-13 | Elevation of Privilege | An agent writing `capability_probes` to lift its own gates | medium | mitigate | `ops/record_probe.py` is the ONLY writer in the tree (grep-confirmed); every other reference is a read | closed |
| T-02-14 | Repudiation | Collector runs, fails, reports having run | high | mitigate | `check_metric_gaps` reads `publications`/`metrics_timeseries` only, never a collector-ran signal (`metrics/collector.py:641-656`) | closed |
| T-02-15 | Information Disclosure | Alert channel cried-wolf into being muted | medium | mitigate | D-43 tiering (`metrics/collector.py:680-764`) plus one-per-finding-per-hour cooldown (`:782-798`) | closed |
| T-02-16 | Tampering | Write-time normalization silently rewriting observations | medium | mitigate | Verbatim platform-prefixed `metric_name`, no rounding (`metrics/collector.py:397-434`); `value DOUBLE PRECISION` (`002_full_schema.sql:452`) | closed |
| T-02-17 | Tampering | Probe row written on API-echo evidence instead of observation | medium | mitigate | Non-empty `--evidence` enforced, no `--force`, no default (`ops/record_probe.py:98-127`) | closed — **see DV-4** |
| T-02-18 | Tampering | Builder/guard disagreement about a probe's state | medium | mitigate | Probe booleans derived from `capability_probe_passed(conn, …)` at submit time — one DB read shared with the guard (`ops/submit.py:306-381`) | closed |
| T-02-19 | Tampering | Shared/singleton adapter publishing to the wrong account | high | mitigate | One `ZernioPublisher` per channel inside the loop (`ops/submit.py:762-833`); constructor refuses an empty `account_id` (`connectors/zernio_client.py:503-523`) | closed |
| T-02-SC | Tampering | pip installs / supply chain | low | **accept** | No new packages this phase; `zernio-sdk` `[SUS]` never installed (D-33), pinned by `test_no_production_module_imports_the_vendor_publishing_sdk` plus a negative control covering the dynamic `importlib` spelling | closed (accepted) |

*Status: open · closed · open — below high threshold (non-blocking)*
*Severity: critical > high > medium > low — only open threats at or above `workflow.security_block_on` (high) count toward `threats_open`*
*Disposition: mitigate (implementation required) · accept (documented risk) · transfer (third-party)*

---

## Deferred Verifications

Closed threats whose evidence is weaker than live observation. None is an open threat; each is
a claim whose strength is recorded rather than rounded up.

**DV-1 — T-02-09 is closed on MOCK EVIDENCE ONLY.** The live TikTok refresh-rotation path
(ROADMAP success criterion 4, plan **02-06**) is unexecuted and operator-gated on a TikTok
developer app that does not exist yet. The write-ahead design is sound, present in code, and
identical to the already-proven publish outbox path — but it has never been exercised against
the real platform's failure modes: network timeouts, TikTok-specific error shapes, clock skew.
A mock transport cannot exhibit those. **Do not read this file as proof that token rotation
survives a real crash.** Closing 02-06 is what upgrades this evidence.

**DV-2 — T-02-03's live visibility probe is DEFERRED, not failed.** No TikTok account exists
(D-46/D-47). The SELF_ONLY pin was confirmed still armed and no `(tiktok, public_visibility)`
probe row exists, which is the correct fail-closed state: the gate refuses rather than assumes.
Recorded as a deferred verification so a future reader does not mistake "no probe row" for
"probe passed".

**DV-3 — T-02-11's `state` check is in-process only.** WR-13 of the 2026-08-31 code review
removed the write-only secret-store copy of the nonce, which had no reader anywhere and read
like a persisted CSRF control it was not. The in-process comparison is correct and sufficient
for the CLI's single-process flow **as implemented**. It would NOT protect a two-invocation
flow (code pasted in a later process). If REQ-015's direct-OAuth track ever changes that flow,
this threat must be re-opened rather than assumed still covered.

**DV-4 — T-02-17's control is PROCEDURAL, not code-enforced.** `ops/record_probe.py` enforces
that `--evidence` is non-empty; it does not check that the text names the logged-out check.
That requirement lives in `02-07-PLAN.md:180` as an acceptance criterion audited by a human.
This matches the plan's own stated mitigation ("acceptance criteria audit it") and is closed on
that basis, but it is weaker than code-level enforcement — an operator can satisfy the letter
with any non-empty string.

---

## Accepted Risks Log

| Risk ID | Threat Ref | Rationale | Accepted By | Date |
|---------|------------|-----------|-------------|------|
| R-02-01 | T-02-06 | Public, permanent, UUID-keyed asset URLs. The platform fetches the media unauthenticated, so the bucket must be public; the key is a v4 UUID, unguessable in practice. World-readable to whoever holds the URL, accepted knowingly rather than discovered later. | Operator (D-35) | 2026-08-27 |
| R-02-02 | T-02-SC | Supply chain via pip. No new packages were added this phase, and `zernio-sdk` — audited `[SUS]`: published the same day research ran, unknown downloads, a marketing site rather than a code host as its "repository" — is never installed (D-33). Residual risk is that of the already-installed set. | Operator (D-33) | 2026-08-27 |

---

## Security Audit Trail

| Audit Date | Threats Total | Closed | Open | Run By |
|------------|---------------|--------|------|--------|
| 2026-08-31 | 20 | 20 | 0 | gsd-security-auditor (ASVS L1, block_on: high) |

No `## Threat Flags` entry in any SUMMARY named surface outside the register. 02-01/02-02/02-03
each declare "None — every boundary this plan crosses is in its own register"; 02-04, 02-05,
02-07 and 02-08 carry no such section, so their Accomplishments / Issues / Decisions were read
directly instead. The six defects in `02-07-SUMMARY.md` are correctness bugs, since fixed, and
map onto register entries above — not new attack surface. `orchestrator/scheduler.py` was
checked directly: it wires already-audited job callables and opens no trust boundary of its own.

---

## Sign-Off

- [x] All threats have a disposition (mitigate / accept / transfer)
- [x] Accepted risks documented in Accepted Risks Log
- [x] `threats_open: 0` confirmed
- [x] `status: verified` set in frontmatter
- [x] Evidence weaker than live observation recorded in Deferred Verifications rather than absorbed into the zero

**Approval:** verified 2026-08-31

> **This file certifies the threat register, not the phase.** Phase 02 is not
> implementation-complete: plan 02-06 is unexecuted and ROADMAP criterion 4 is open. See
> DV-1 — the two are the same gap seen from two directions.
