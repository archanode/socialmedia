---
spike: 001
idea: autonomous-multi-brand-media
name: higgsfield-economics
type: standard
validates: "Given the Higgsfield API, when credit cost per model per second and real max duration are measured, then the Plus-tier floor assumption is confirmed or refuted"
verdict: PARTIAL
related: []
tags: [higgsfield, generation, phase-03, cost-model, desk-research]
---

# Spike 001: Higgsfield economics

Numbered to match `GSD_KICKOFF.md` §6 SPIKE-001, not GSD's own sequential ordering, so the
ID stays stable across documents.

**Status: desk-research half COMPLETE, measurement half NOT RUN.** Verdict `PARTIAL`, for the
same reason SPIKE-002 is partial: the remaining half needs an account nobody has yet. Every
question this spike exists to answer about *cost* is still open, and this document is careful
to say so rather than to dress up secondary sources as measurements.

Sources fetched 2026-08-31. Everything tagged below is transcribed from the page named, not
recalled.

## What This Validates

Given the Higgsfield API, when credit cost per model per second and real max duration are
measured, then the Plus-tier floor assumption is confirmed or refuted.

Higgsfield's per-model credit costs are **the load-bearing assumption in the whole cost
model** (ROADMAP §Spikes). If they are materially worse than assumed, Phase 3's shape changes —
which is exactly why the roadmap gates Phase 3 on this rather than letting planning proceed on
a `[M]`.

---

## The headline: the brief's access assumption looks WRONG, and that is the useful finding

The brief assumes a **consumer subscription tier** (Plus, ~$39–49/mo) is what issues API keys,
and models cost from there. The primary docs do not describe it that way.

> **`[V]` docs.higgsfield.ai/docs, fetched 2026-08-31** — the documentation directs users to
> *"Create and manage server-side credentials in Higgsfield Cloud"* at `https://cloud.higgsfield.ai`.

API credentials come from **Higgsfield Cloud, a separate platform account**, not from the
consumer higgsfield.ai subscription the brief priced. Whether Cloud bills by subscription tier,
by usage, or by some third scheme **could not be determined** — see the wall below.

This does not yet invalidate the Plus-tier floor. It relocates the question: the number to
verify is no longer "what does Plus cost", it is "what does a Cloud API account cost, and is it
the same credit pool at all". **Do not carry the brief's ~$39–49/mo into a plan as a fact.**

### A `[V]`-tagged claim in our own roadmap is wrong

ROADMAP §Spikes records as already-verified: *"the official API at `platform.higgsfield.ai`"*.

> **`[V]` docs.higgsfield.ai/docs, fetched 2026-08-31** — the documented base URL is
> `https://api.higgsfield.ai/higgsfield-ai/soul/v2/standard`. Credentials are managed at
> `cloud.higgsfield.ai`.

Neither is `platform.higgsfield.ai`. Correct the roadmap. This matters beyond a typo: it is a
claim carrying a `[V]` tag that no longer matches the primary source, and `[V]` is the tag the
whole evidence chain treats as unquestionable. Recorded here rather than silently fixed.

---

## What desk research CONFIRMED `[V]`

All from primary sources — the vendor's own docs, repo, or site.

| Claim | Status | Source |
|---|---|---|
| Auth header is `Authorization: Key ${HF_API_KEY_ID}:${HF_API_KEY_SECRET}` | **CONFIRMED** — matches the brief exactly | docs.higgsfield.ai/docs |
| An official Python SDK `higgsfield-client` exists | **CONFIRMED** | github.com/higgsfield-ai/higgsfield-client, pypi.org/project/higgsfield-client |
| SDK supports sync and async usage | CONFIRMED | SDK README |
| SDK auth via env vars: `HF_KEY="key:secret"`, or `HF_API_KEY` + `HF_API_SECRET` | CONFIRMED | SDK README, verbatim |
| API base host | **CORRECTED** — `api.higgsfield.ai`, not `platform.higgsfield.ai` | docs.higgsfield.ai/docs |
| API keys issued from a separate Cloud account | **NEW** — not in the brief | docs.higgsfield.ai/docs |

The brief's *technical* description of the integration is therefore sound: official SDK, that
auth scheme, async jobs. It is the *commercial* description that did not survive contact.

## What remains `[M]` — vendor claims, useful but not measurements

> **`[M]` higgsfield.ai/mcp, fetched 2026-08-31, verbatim:** *"Higgsfield tools use the same
> credit system as the Higgsfield platform. Each generation costs credits based on the model
> and resolution. Your existing Higgsfield plan credits work seamlessly through any connected
> agent."*

Read this narrowly. It is the vendor describing **MCP and CLI** access, and it is a marketing
page. Two reasons not to promote it:

1. **It may not cover the REST API.** MCP/CLI and the Cloud REST API are presented as different
   products on different hosts. "Agent access uses your plan credits" is not the same statement
   as "Cloud API keys draw on your plan credits", and only the second one prices Phase 3.
2. It is a vendor claim about its own billing, which is the class of claim `[M]` exists for.

**Model names the vendor lists** `[M]` (higgsfield.ai/mcp — "30+ models", ~a dozen named):
Nano Banana Pro, Google Omni Flash, Seedance 2.5, Seedream 5.0 Lite, Seedance 2.0, Kling 3,
GPT Image 2, Soul 2.0, Cinema Studio, Flux, Minimax Hailuo, Veo.

> **Stack note for `CLAUDE.md`.** The decided stack names *"Seedream 4.5 and Nano Banana Pro for
> images"*. Nano Banana Pro is still listed; **Seedream 4.5 is not — the vendor now lists
> Seedream 5.0 Lite**, and the SDK README's only worked example is
> `bytedance/seedream/v4/text-to-image`. So the docs, the SDK and the marketing page disagree
> about which Seedream generation is current. Resolve against the live model list during the
> measurement half; do not pin a version in a plan before then.

## What is `[F]` and must not be encoded

Every per-model credit number I could reach is **third-party or vendor-marketing**, unreplicated,
with no disclosed methodology. Numbers seen in search results — "Kling 3.0 ≈ 6 credits per
5-second clip", "Sora 2 burns 40–70 credits", "a 15-second Seedance 2.0 clip ≈ 90 credits",
tier prices of $19/$47/$99 — come from review blogs and the vendor's own blog.

**None of them are recorded in this file as data, deliberately.** They are the exact shape of
claim CLAUDE.md's evidence discipline forbids promoting: plausible, specific, repeated across
sites that cite each other, and unverifiable without an account. Encoding them would put a
fabricated cost model into Phase 3's planning with a number attached, which is worse than
having no number at all — a wrong number gets optimized toward; a missing one gets measured.

If the measurement half returns real figures, they enter as `[V]` with the date and the model
version they were measured against.

---

## The wall: what desk research CANNOT answer, and why

Both remaining blockers are login walls, not gaps in searching.

1. **`cloud.higgsfield.ai` is a login-gated redirect.** Fetching it returns only an
   "API Management" header and "Redirecting…". No pricing, no plan names, no signup terms are
   reachable unauthenticated.
2. **`higgsfield.ai/pricing` is a JavaScript-rendered shell.** Fetching it returns navigation
   and metadata only — zero tier or credit content in the served HTML.

So the four questions the spike exists to answer are all still open:

- [ ] actual credit cost per model per second
- [ ] real maximum duration per model
- [ ] whether 9:16 output is clean at 1080×1920
- [ ] **which subscription tier issues API keys** — now reframed: *is Cloud API access a
      subscription at all, or usage-billed separately from the consumer plan?*

## Next: the measurement half (operator-gated)

This is where SPIKE-001 sits exactly where SPIKE-002 sat — one account away.

1. **Register at `cloud.higgsfield.ai`** and record what the signup actually offers: plan names,
   prices, whether credits are shared with a consumer subscription, and whether a free or trial
   tier issues working API keys. This single step answers the reframed tier question and is the
   highest-value action in the whole spike.
2. Issue an API key pair; confirm `Authorization: Key ID:SECRET` against a real call. (The
   header format is already `[V]`; this confirms the key *works*, which is different.)
3. Generate one short clip per candidate model, recording **credits charged, wall-clock time,
   output resolution and actual duration** — per model, per second. These are the numbers the
   cost model needs.
4. Generate 9:16 explicitly and inspect for letterboxing or upscaling artifacts at 1080×1920.
5. Compare measured cost-per-post against the brief's assumed floor and return **CONFIRMED or
   INVALIDATED**. Per ROADMAP §Spikes: *"If SPIKE-001 or SPIKE-003 returns INVALIDATED, stop and
   report before replanning."*

**Do not skip step 1 by buying the tier the brief assumed.** That assumption is the thing under
test, and the primary docs already suggest it is aimed at the wrong product.

---

## Sources

Fetched 2026-08-31. Primary sources only; the third-party pricing blogs that appeared in search
are deliberately excluded from this list, because citing them here would lend them a durability
they have not earned.

- <https://docs.higgsfield.ai/docs> — base URL, auth header, Cloud credential issuance
- <https://github.com/higgsfield-ai/higgsfield-client> — SDK surface, env-var auth, worked example
- <https://pypi.org/project/higgsfield-client/> — package existence
- <https://higgsfield.ai/mcp> — the credit-system statement quoted above, model-name list
- <https://cloud.higgsfield.ai/> — login wall (recorded as a negative result)
- <https://higgsfield.ai/pricing> — JS shell, no content served (recorded as a negative result)
