---
spike: 001
idea: autonomous-multi-brand-media
name: higgsfield-economics
type: standard
validates: "Given the Higgsfield API, when credit cost per model per second and real max duration are measured, then the Plus-tier floor assumption is confirmed or refuted"
verdict: CONFIRMED
related: []
tags: [higgsfield, generation, phase-03, cost-model, desk-research, mcp]
---

# ⚠ READ THIS SECTION FIRST — 2026-09-01 UPDATE SUPERSEDES MUCH OF WHAT FOLLOWS

Two things changed after the original desk research below was written. Both are
corrections to *my* conclusions, not to the brief, and the original text is kept
underneath so the reasoning that was wrong stays inspectable.

## 1. We are not using the Cloud API at all — operator, 2026-09-01

The research below concluded that API keys come from `cloud.higgsfield.ai`, a
separate product, and that the brief's consumer-tier assumption was therefore
"aimed at the wrong product". **That was right about the Cloud API and wrong as a
conclusion about this project.**

The operator has a purchased **Higgsfield Studio** (consumer) package and drives
it through **MCP / CLI**, not through Cloud API keys. So the consumer subscription
IS the correct product to price, and the brief was aiming at the right one after
all. My "wrong product" framing is withdrawn.

The integration path is `[V]` from higgsfield.ai/mcp and /cli, read in-browser:

  - **MCP endpoint:** `https://mcp.higgsfield.ai/mcp` — added as a connector.
  - **CLI:** `npm i -g @higgsfield/cli`, then `higgsfield auth login`
    (completes sign-in **in a browser it opens**), then companion skills via
    `npx skills add higgsfield-ai/skills`.
  - **Claude Code is explicitly a supported client** for both, alongside ChatGPT,
    Cursor, Grok, OpenClaw, Hermes.
  - A 3-day free trial with 100 credits is offered on MCP connect.

### The credential: measured 2026-09-01/02, not assumed

`higgsfield auth login` is an interactive browser sign-in, and this system runs
unattended as LocalSystem under REQ-010 with nobody at a callback. That framing
was right; the conclusion I drew from it was wrong, and the measurement is worth
more than the prediction was.

**WHERE IT LANDS** `[V]` — `C:\Users\dangh\.config\higgsfield\credentials.json`,
263 bytes, **plaintext JSON, no DPAPI, no encryption**:

```
auth_version   = 2
access_token   = <36 chars>
refresh_token  = <48 chars>
expires_at     = 1788384452   ->  2026-09-02T21:27:32Z
token_type     = bearer
scope          = <42 chars>
```

**ACCESS: SOLVED — it is a PATH problem, not a permission wall** `[V]`. A
scheduled task run as `NT AUTHORITY\SYSTEM` on 2026-09-02 reported:

```
whoami                 : nt authority\system
USERPROFILE            : C:\WINDOWS\system32\config\systemprofile
operator file readable : True          <- and it PARSED the JSON, not merely stat'd it
own profile exists     : False
```

The file's ACL already grants `NT AUTHORITY\SYSTEM` FullControl, so the service
principal can read the operator's credential today. It simply resolves `~` to
`C:\WINDOWS\system32\config\systemprofile` and finds nothing there.

> **My original prediction was WRONG and is recorded here rather than quietly
> replaced.** I expected a repeat of deviation 3 — `keyring` → Credential Manager
> is DPAPI in USER scope, so only the storing account can decrypt it, which is
> what forced the machine-scoped store. I assumed a Node CLI would hit the same
> wall. It does not: the credential is user-scoped by LOCATION, not by
> ENCRYPTION, and that is a far cheaper problem. Plaintext is worse for secrecy
> and better for portability, and here portability is what was in doubt.
>
> The fix is mundane — point the CLI at the operator's path (env var, or a copy
> into SYSTEM's profile, or read the file and inject the token). No architecture
> changes on this account.

**WHAT IS STILL OPEN, and it is now the real question** — the credential is a
**24-hour access token with a refresh token**, persisted as a file the CLI
rewrites in place. That is structurally identical to TikTok, which this project
already ranks as *"the highest-probability silent outage in the whole system"*:

- [ ] **Does the refresh token ROTATE (single-use)?** If yes, a crash between
      Higgsfield issuing a new pair and the file being rewritten loses the
      account until a human re-authenticates in a browser — REQ-015 verbatim, and
      a plain in-place file write has no transactional guarantee whatever. Phase
      3 would need that file behind the same write-ahead marker as
      `connectors/tiktok_oauth.py`, which is already built and crash-proven.
- [ ] **Does the CLI refresh unattended, or bounce to a browser on expiry?** If
      it bounces, unattended generation dies every 24 hours.

### MEASURED 2026-09-02T21:43Z — 16 minutes PAST the stated expiry

An authenticated API call **succeeded with a nominally expired access token, and
no refresh occurred.**

```
$ higgsfield workspace list          # must hit the API; returns real data
ID                                    NAME     PLAN   CREDITS  SELECTED
61dac200-4177-4923-ac0f-92e5d43da429  Private  ultra  1132.5

credentials.json afterwards: UNCHANGED
  LastWriteTime  09/01/2026 23:27:33   (unchanged)
  expires_at     1788384452 = 2026-09-02T21:27:32Z   (in the PAST, unchanged)
  access fp      369c30627435          (unchanged)
  refresh fp     cfef2fadfb82          (unchanged)
```

**What this settles `[V]`:**

- **The CLI does NOT bounce to an interactive browser sign-in at expiry.** That
  was the worst case for unattended operation and it did not happen.
- **`expires_at` is softer than the field implies.** The server accepted the
  token past it. Whatever drives a refresh, it is not the CLI eagerly checking
  that timestamp — the file was not touched at all.
- Plan confirmed **ultra**; balance 1132.5 credits.

### ROTATION OBSERVED 2026-09-02T23:44 — IT ROTATES. `[V]`

The paragraph that stood here said rotation was unobserved and recommended
designing as if it rotated on an asymmetric-cost argument. **It is no longer a
recommendation.** A later read-only command triggered a real refresh, and the
file was compared against the fingerprints recorded above:

```
                  before (21:43)     after (23:44)
LastWriteTime     09/01 23:27:33  →  09/02 23:44:23     rewritten
expires_at        2026-09-02T21:27:32Z → 2026-09-03T21:44:23Z   new 24h window
access_token fp   369c30627435    →  c63a8b3d20a3       CHANGED
refresh_token fp  cfef2fadfb82    →  9d60fe070a7a       CHANGED   <-- THE ANSWER
```

**The refresh token ROTATES** `[V]` — confirmed by two independent reads of the
same file against a baseline captured before the event.

Be precise about what that does and does not establish, because an earlier draft
of this section was not. What was measured is that **both fingerprints changed
across a refresh**: rotation happened. Whether the PREDECESSOR refresh token is
invalidated — true single-use — was not measured and remains `[M]`. Proving it
would mean replaying a superseded token and watching it be rejected, which risks
the live account for a result that changes nothing downstream.

Nothing downstream depends on the distinction. If it is single-use, a crash in
the rotation window loses the account; if it is merely rotating, the crash still
leaves a file we cannot trust to hold the live pair. Both demand the same
control, so the engineering answer is settled even though the mechanism is not.
Design pessimistically, and do not let "single-use" get written down as measured.

This is TikTok's failure mode exactly, on a second provider:

> a crash between Higgsfield issuing the new pair and the file being rewritten
> loses the account until a human re-authenticates in a browser — on a system
> whose entire purpose is running unattended.

And the CLI persists it with a **plain in-place file write**, which carries no
transactional guarantee whatever. There is no marker, no fsync ordering we
control, and no way to tell after a crash whether the pair on disk is the live
one.

**PHASE 3 MUST put this file behind the write-ahead marker pattern in
`connectors/tiktok_oauth.py`** — built, and crash-proven across 10 scenarios for
precisely this shape. That is now a requirement, not caution.

Note what this also does to `02-SECURITY.md` DV-1. That entry records T-02-09 as
closed on MOCK evidence only, against the TikTok track. The same class of defect
is now CONFIRMED live on the Higgsfield track, which raises rather than lowers
the value of the mock-proven design — the pattern was right, and here is a second
provider that needs it.

> **RECOMMENDATION FOR PHASE 3: design as if it rotates, and stop waiting for the
> observation.** The costs are asymmetric and that settles it without the
> measurement. If the refresh does NOT rotate, putting the credential file behind
> the write-ahead marker pattern costs a few lines and some indirection. If it
> DOES rotate and we did not, a crash in the rotation window loses the account
> until a human re-authenticates in a browser — on a system whose whole point is
> running unattended, and whose own ledger already ranks this exact failure as
> "the highest-probability silent outage".
>
> The pattern is built and crash-proven in `connectors/tiktok_oauth.py` across 10
> scenarios. Reusing it is cheaper than continuing to wait for an event that may
> not occur for days, and cheaper than being wrong about it once.

**Two corrections to my own instructions, recorded because both wasted a cycle:**
`higgsfield account` is a command GROUP, not a leaf — it prints help and never
authenticates, which is why the first attempt left the file untouched and looked
like a finding. The leaf is `account status`, and even that fails early on
`No workspace selected` before reaching the API. `workspace list` is the verb that
actually exercises auth. Use it for any future credential probe.

Do not finalise Phase 3's generation design until those two are answered. The
ACCESS question that used to sit here is closed.

## 2. The credit costs are PUBLISHED, and I have them `[V]`

The pricing page defeated `WebFetch` (JS shell) but renders fine in a browser.
Read 2026-09-01 from `higgsfield.ai/pricing`. This converts the spike's central
question from "needs measuring" to "published, verify by spot-check".

**Plans** (annual billing, EUR, ex-VAT — note the brief assumed USD):

| Plan | Price/mo (annual) | Price/mo (monthly) | Credits/mo |
|---|---|---|---|
| Free | — | — | limited use |
| Starter | €19 | €19 | 270 |
| **Plus** | **€47** | €59 | **1,200** |
| Ultra | €99 | €129 | 3,000 / 6,000 / 9,000 |

**THE BRIEF'S ASSUMPTION IS CONFIRMED.** It assumed Plus at ~$39–49/mo is the
floor `[M]`. Plus is **€47/mo billed annually** — inside that range. The
load-bearing assumption of the whole cost model holds.

**THE CATCH THAT MATTERS MOST — verbatim from the pricing page:**

> *"Unlimited models and Free Generations on plans are accessible only via
> higgsfield.ai and are **not accessible on MCP/CLI**, Canvas or Supercomputer."*

Every "unlimited Nano Banana Pro / Kling 3.0" perk advertised on the plans is
**void on our integration path**. Automated generation draws from the fixed
monthly credit allowance and nothing else. Any cost model that assumed the
unlimited tiers would be wrong by an unbounded factor, and this single sentence
is the reason to read a pricing page rather than a pricing blog.

**Per-model credit costs `[V]`** (excerpt — the page lists ~90 video and ~20
image models; these are the ones relevant to us):

*Images (per image):*

| Model | Credits |
|---|---|
| **Higgsfield Soul 2.0** | **0.12** |
| Higgsfield Soul / Reve / Soul Inpaint | 0.25 |
| Wan 2.2 | 0.5 |
| Nano Banana / Seedream / GPT Image / FLUX.2 Pro | 1 |
| **Nano Banana Pro** | **2** |
| Nano Banana Pro 4K | 4 |

*Video (per 5s unless stated):*

| Model | Credits |
|---|---|
| Seedance 1.5 480p | 1 |
| Seedance 1.5 720p | 3 |
| **Kling 3.0 720p** | **7** |
| **Kling 3.0 1080p** | **8** |
| Kling 3.0 4K | 30 |
| Sora 2 720p | 10 / 4s |
| Seedance 2.0 720p / 1080p / 4K | 22 / 45 / 110 |
| Google Veo 3.1 1080p | 29 / 4s |

**What this means in posts.** On Plus (1,200 credits/mo), a daily cadence of one
1080p 5s Kling 3.0 video plus one Nano Banana Pro image per day costs
`30×8 + 30×2 = 300 credits/mo` — **25% of the allowance**, leaving room for ~4×
that volume or for the exploration quota REQ-012 requires. Starter's 270 credits
would NOT cover that cadence. **Plus is genuinely the floor, exactly as the brief
said, and for the volume the brief had in mind.**

## What is still genuinely unmeasured

The spike's remaining questions are narrower than they were, and one is new:

- [ ] **Does `higgsfield auth login` persist a credential that survives unattended
      operation?** NEW, and now the blocker. See the warning above.
- [ ] Does a real generation charge what the table says? (spot-check, 1 image)
- [ ] Is 9:16 output clean at 1080×1920? Higgsfield's own CLI example advertises
      "a finished 9:16 video", so the aspect ratio is supported `[M]`; the
      QUALITY question is unanswered.
- [ ] Real wall-clock time per generation — matters for the scheduler, not cost.
- [ ] **Which tier is the operator's purchased package?** Unknown, and it sets
      the actual monthly credit budget. Asked.

The original desk research follows, unedited.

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
