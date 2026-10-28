# Autonomous Multi-Brand Media System — Research Findings & Build Specification

**Prepared:** August 2026
**For:** the Claude Code project at `C:\Users\dangh\Projects\media`
**Status:** research complete, design proposed, build prompt included (Part D)

---

## How to use this document

Part A records the decisions you made and the research behind them. Part B is the recommended system design. Part C is the critical path, risks, and cost model. **Part D is the prompt to paste into Claude Code** to start the build.

Everything in Parts A–C exists so that Part D is short enough to be useful and grounded enough to be right. When Claude Code needs to know *why* something is the way it is, point it back here.

Research claims are tagged:

- **[V]** verified against a primary source (platform developer docs, official SDK, vendor pricing page)
- **[E]** evidenced by a study with disclosed sample size and methodology
- **[M]** mixed — consistent secondary consensus, no primary confirmation
- **[F]** folklore — widely repeated, no evidence found, or contradicted

The distinction matters operationally: **[V]/[E] items get hard-coded as rules. [M] items become weighted priors the system tests. [F] items are excluded entirely.** Encoding folklore as fact is how these systems quietly go wrong.

---

# PART A — DECISIONS AND RESEARCH

## A0. Your decisions (locked)

| Area | Decision |
|---|---|
| Scope | Multiple independent brand "assets", each with Facebook + Instagram + TikTok |
| Team | CMO-led agent department, each specialist owning a domain |
| Priority | Continuous research and self-optimization — this is the point of the system, not a feature of it |
| Research data | Self-hosted scraping / browser automation |
| Publishing | Official platform APIs |
| Video | Higgsfield |
| Images | research-recommended |
| Language | English only |
| Cadence | 3–5 posts per week per channel |
| Autonomy | Approval gate at launch, graduating to unattended per asset as quality holds |
| CMO authority | Free on strategy and tactics; spend bounded by a hard cap |
| Runtime | Claude Agent SDK, Python, always-on Windows desktop |
| Dashboard | Web app reachable from anywhere |
| Budget | $150–500/month all-in |
| Accounts | Mix of existing and brand-new |

**Still outstanding:** the asset roster itself — how many brands, their verticals, audiences, and goals. Part B section B8 defines the onboarding schema to fill in per asset. The architecture is asset-agnostic, so this doesn't block the build; it blocks the first real cycle.

---

## A1. Platform reality — what the APIs actually allow

### Instagram [V]

Publishing is a two-step container → publish flow: `POST /{ig-user-id}/media` returns a `creation_id`, then `POST /{ig-user-id}/media_publish`. Supported: single image, carousel (up to 10 children), Reels, and **Stories** (added 2023, still current). Feed video has been folded into Reels — new video posts are Reels.

Two authentication paths now coexist. The classic Graph API path via Facebook Login still requires the Instagram account be linked to a Facebook Page. The newer **Instagram API with Instagram Login** explicitly does not: *"This API setup does not require a Facebook Page to be linked to the Instagram professional account."* For a multi-brand system this is materially simpler — one fewer object to create and link per brand. Scopes: `instagram_business_basic`, `instagram_business_content_publish`, `instagram_business_manage_messages`, `instagram_business_manage_comments`.

Quota: **100 API-published posts per rolling 24 hours per account.** A carousel counts as one. At 3–5 posts/week you will never approach this.

Insights are available per media and per account, but **retained only 90 days** — the system must pull and persist metrics into its own warehouse continuously, not query Meta retroactively.

Comments can be read and replied to via API with `instagram_business_manage_comments`.

### Facebook Pages [V]

Endpoints: `/{page-id}/feed`, `/photos`, `/videos`, `/video_reels` (3-phase upload), `/photo_stories`, `/video_stories`. Reels are limited to 30 API-published per 24h. Rate limiting is Business Use Case based: `4800 × engaged users` calls per 24h, with an `X-Business-Use-Case-Usage` header exposing current consumption — read it and back off proactively rather than reacting to 429s.

Token strategy: exchange a short-lived user token for a long-lived one, then fetch Page tokens from `/{user-id}/accounts`. **Long-lived Page access tokens do not expire** absent an invalidation event. Better still: use a Meta **System User** token from Business Manager — designed for server-to-server automation and not tied to a human's login session, which removes the "someone changed their password and production broke" failure mode.

### The App Review question — and the shortcut [V]

This is the single biggest piece of good news in the platform research. **An app in Development Mode can call these APIs without App Review for any account added as an Admin, Developer, or Tester on the app.** Since you own every account in this system, you can add each Instagram and Facebook account as a Tester on one Meta app and operate in Development Mode indefinitely. App Review is only required for Standard or Advanced Access — acting on accounts you don't administer.

If you do go through review, 2026 reports put turnaround around **20 days**, up from historical norms, driven by a flood of low-quality submissions.

**Design implication: plan the Meta side around Development Mode. Do not build the project timeline around App Review.**

### TikTok — the actual blocker [V]

The Content Posting API works, but the restriction is explicit and confirmed current: *"Unaudited API Clients can only post contents in `SELF_ONLY` viewership,"* and *"Unaudited API Clients can allow up to 5 users to post in a 24 hour window."*

Passing the audit lifts the private-only restriction. Post-audit, roughly **15 posts/day per creator account** and a 24h active-creator cap sized to your audit application.

The audit requires: a public website with visibly linked Privacy Policy and Terms of Service on the exact registered domain, a demo video showing the complete end-to-end flow for every requested scope, written justification per scope, and — critically — the app **must not be for private or personal use**. A one-person "I run my own brands" system reads uncomfortably close to TikTok's stated disqualifier. Frame it as what it is: a media agency system operating brand accounts.

Timeline: TikTok says several days to two weeks. Realistically **3–6 weeks end-to-end for a first-time applicant** including the website build and any resubmission.

The **Research API is not available to you** — TikTok's own FAQ states creators, advertisers, and commercial users are not eligible. It remains academic-institution gated.

### AI disclosure — the one place non-compliance is actually penalized [E]

No platform algorithmically penalizes content for being AI-generated. This was checked specifically and holds across sources:

- Instagram's December 2025 originality push targets **reposted, aggregated, watermarked, and templated mass-produced** content. Accounts that are "primarily non-original" can lose recommendation eligibility. An original AI-generated Reel is not in that category.
- YouTube's July 2025 monetization policy is the clearest precedent: it restricts AI content "made with generic templates giving the impression of mass production **without adding the creator's original, authentic insight**." AI-assisted content with genuine creative input stays fully monetizable.
- Meta and TikTok auto-apply disclosure labels via C2PA metadata detection. No source, official or independent, confirms these labels reduce distribution.
- Instagram's "AI Creator" label (May 2026) is an opt-in profile badge plus auto-applied per-post "AI info." Meta frames it purely as transparency, with no ranking mechanism described.

**But:** TikTok penalizes **non-disclosure** — first violation adds the label plus a reported 48-hour distribution reduction, escalating on repeat.

**Three rules follow, and they are the opposite of the intuitive ones:**

1. **Always set the platform AI-disclosure flag at upload.** The risk is hiding AI use, not using AI.
2. **Embed C2PA/IPTC metadata at generation time** so platform auto-detection works with you rather than catching you.
3. **Never let creative converge on a template.** "Mass-produced feel" is the actual thing being penalized, and a generation pipeline is structurally prone to it. This makes the diversity guardrail in B6 a compliance requirement, not just a quality preference.

One caveat that is about humans rather than algorithms: a 2,000-person study found 52% of people felt *less engaged* with content after learning it was AI-generated, even though 56% preferred AI-written copy in blind tests. Disclosure is correct and required; it also has an audience cost worth knowing about.

### Automation policy [V/M]

Programmatic posting through official APIs is the intended use of these APIs and carries no policy risk. What is explicitly prohibited, with a documented enforcement ladder on TikTok, is **automated liking, following, commenting for growth, and purchased engagement**. TikTok's Community Guidelines name "scripts or tools designed to bypass TikTok's systems" directly.

**Do not build automated engagement tooling into this system on any platform.** Automated *replies to your own posts' comments* are a different thing and are not prohibited — but keep them rate-limited and non-templated, because identical replies at inhuman speed is exactly the pattern that trips automated enforcement regardless of what the terms technically permit.

---

## A2. The research engine — what can actually be collected

Your highest priority is continuous, genuine research. Here is what that can be built on.

### Free and stable sources — use these first, no scraping risk

**TikTok Creative Center** [V] is the single highest-value source and requires no scraping at all. Still free and open in 2026: trending hashtags, sounds, creators, keyword insights, a Top Ads database with second-by-second retention curves, and Top Products. Trend windows from 24 hours to 120 days. A free TikTok-for-Business login unlocks the full Top Ads database.

**YouTube Data API v3** [V] — free, 10,000 quota units/day. A `search.list` costs 100 units, so ~100 searches/day fits the free quota. Useful as a cross-platform trend proxy via Shorts.

**Meta Ad Library API** [V] — free, requires a Meta developer app plus Business Verification. Returns competitor ad creative and messaging, delivery dates, spend and impressions as **ranges only**. It does **not** include organic posts. Useful for competitor messaging analysis, useless for organic performance.

**Google Trends** [V] — **pytrends is dead** (archived April 2025). The undocumented two-step JSON endpoints still work but need hand-rolling. An official Trends API exists but is limited-access alpha. Treat as a small maintenance item or use a cheap maintained scraper.

**Reddit** [V] — effectively closed. The Responsible Builder Policy (June 2026) 403s unauthenticated endpoints; free tier is non-commercial only; commercial pricing starts around $12,000/month. Not a viable automated source.

**Meta Content Library** — academic and nonprofit only, applied via ICPSR. You do not qualify. Rule it out.

### Scraping — what still works [E]

An independent May 2026 benchmark tested 7 tools against 31 real anti-bot targets across 3 sweeps:

| Tool | Success | Note |
|---|---|---|
| **nodriver** | 28/31 (90%) | Drives Chrome over direct CDP, bypassing Playwright's detectable automation handshake |
| CloakBrowser | 26/31 | Patched Chromium fork |
| curl_cffi | 26/31 | HTTP-only, ties a full browser |
| **Patchright** | 25/31 | Playwright fork; better with `channel=chrome` |
| **Camoufox** | 25/31 | Firefox-based; passes some Google-family checks Chrome tools fail |
| Vanilla Playwright | 24/31 | Weak baseline |
| rebrowser-playwright | 24/31 | Unmaintained since Sept 2024 |

The structural insight: **detection now happens at the automation-protocol layer**, not just JS fingerprinting. This is why nodriver — which skips Playwright's CDP signature entirely — beats stealth patches applied on top of Playwright. And critically: **a residential proxy alone does not solve automation detection.** It fixes the IP layer only; TLS handshake, HTTP/2 frame ordering, navigator properties and canvas fingerprints all come from the browser itself.

**Recommendation: nodriver primary, Camoufox as a diversity fallback. Not vanilla Playwright for anything Meta or TikTok facing.**

### Selector churn is the normal operating condition, not an edge case [V]

TikTok's internal endpoints change every **4–8 weeks** and its frontend every **2–4 weeks**. Instagram rotates GraphQL `doc_id` values every **2–4 weeks** as a deliberate anti-scrape measure. Instagram's logged-out hashtag search was removed in 2024 and remains gone.

The architecture must assume breakage. The recommended pattern:

1. Call a frontier model **once per page template** to generate CSS/XPath selectors.
2. Run those selectors deterministically (BeautifulSoup/lxml) for steady-state extraction — free and fast.
3. Re-invoke the LLM **only when a selector returns empty or malformed data**, as a self-healing trigger, plus a weekly canary check per target.

Cost context [E]: LLM extraction on **cleaned text** costs ~$0.58/1,000 pages with Gemini Flash Lite versus ~$6.08 on raw HTML — cleaning the HTML first saves ~10x, more than model choice does. At your volume even full LLM-per-page extraction would run under $5/month, so cost isn't the constraint. The selector-first design is about **failure quality**: a broken selector fails loudly and monitorably; an LLM handed an unexpected page returns plausible-looking garbage silently.

### Identity isolation — the load-bearing safety control

This is the most important architectural decision in the data layer.

**Identity A — the scraper.** Dedicated browser profile with its own cookie jar, storage and fingerprint. Never logs into any business account, ever. Routes exclusively through a residential proxy pool. Datacenter proxies are blocked near-instantly by both platforms' IP-quality scoring.

**Identity B — publishing.** Official API, OAuth tokens, server-to-server. No browser fingerprint surface at all. **Your home IP is fine for this** — TikTok explicitly distinguishes sanctioned API use from "automation tools designed to bypass our systems," and posting 3–5×/week via official APIs is not a risky pattern. The real risk on this side is account-level (unaudited client, policy violations), not IP-based.

The two must never share an egress IP or a session. Platforms build IP-clustering signals that assume same IP means same operator, and can quarantine everything on a flagged IP. **Isolation protects the revenue-generating accounts from collateral damage from research activity** — that's its actual job.

Proxy cost is trivial at this scale: a few thousand page fetches/month at 0.5–1.5MB rendered is 1.5–5GB, which is **$2–20/month** across every major provider (DataImpulse ~$1/GB, Decodo ~$2–4/GB, Bright Data ~$2.50–4/GB).

### Legal reality [informational, not legal advice]

**hiQ v. LinkedIn** (9th Cir. 2022) established that accessing publicly available data does not violate the CFAA. **Meta v. Bright Data** (N.D. Cal., Jan 2024, summary judgment for Bright Data) found Meta's ToS ambiguous as applied to **logged-out** scraping — the court explicitly noted platforms could rewrite their terms to close the gap, so this is not permanent cover.

Net read for a small operator: scraping public logged-out pages sits on reasonably solid ground under current US case law. It is still a ToS violation on TikTok specifically, which names scraping directly. **The realistic enforcement mechanism against a small operator is technical — IP and profile blocking — not litigation.** Platforms sue Bright Data-scale resellers, not one person running a few thousand fetches a month.

**GDPR** applies to you as an EU (Malta) operator regardless of what US case law says, and public accessibility does not exempt personal data. Practical posture: document a legitimate-interest basis, minimize collection to metrics and structural attributes rather than full profile dumps, aggregate and discard identifiable data once patterns are extracted (don't build persistent dossiers on named competitor creators), maintain a public privacy notice, and never resell or publish the raw scraped data.

### One honest note on DIY vs vendor

At your volume, DIY costs $5–25/month in proxies and LLM fallback; a credit-based vendor (ScrapeCreators ~$47 for 25,000 non-expiring credits, CreatorCrawl ~$29/mo) lands at $25–50/month. **The dollar difference is negligible. The real difference is that a vendor absorbs the 2–8 week endpoint churn and you don't.**

You chose DIY, which is legitimate — you get control, data ownership, and no third-party ToS exposure. Go in knowing the recurring cost is engineering time, not infrastructure dollars. **A pragmatic hedge worth considering: DIY for TikTok (whose Creative Center gives you most of what you need for free anyway) and a small non-expiring vendor credit pack as fallback for Instagram specifically**, which has both the fastest-rotating internals and the most anti-bot friction.

### The analysis layer — turning data into strategy

Three concrete, reproducible methods pulled from current practice:

**Outlier scoring.** `Outlier Score = video views ÷ that account's median views in the same window`. A video at 140K views on a 20K-median account scores **7×**. This surfaces *format breakthroughs* rather than "big accounts get big numbers," and it is the right primary scoring metric for competitor analysis.

**Five-layer pattern tagging** for each high-scoring piece: (1) topic cluster, (2) viewer job — skill / time-save / relatability / emotion / entertainment / social currency, (3) hook type — contrarian, curiosity-gap, result-first, authority, challenge, (4) structure — problem→mistake→fix, myth→truth→action, demo sequence, (5) packaging — cut frequency, caption density, audio strategy, CTA style.

**Pattern confidence** = `(Repeatability × Cross-Creator × Recency × Clarity) − Saturation`, each scored 1–5, with a floor of **5–10 examples per tag across 2–3 different creators** before a pattern is trusted enough to act on.

**Trend velocity, not volume.** A sound with 50,000 uses where 30,000 landed in the last 48 hours is early-stage; 500,000 uses growing steadily is saturated. Compute the trailing-48h use-count delta against the trailing-30d delta and flag acceleration. Trends migrate TikTok → Reels → Shorts → LinkedIn, so earlier in the chain means more runway. Saturation markers: large brands and B2B accounts adopting it, appearance in marketing newsletters, or it showing up in your own feed. Act within 24–48 hours of detecting strong velocity.

---

## A3. What actually drives performance — evidence separated from folklore

This section exists so the agents reason from measured reality rather than the LinkedIn-growth-advice corpus they were trained on. The separation between evidenced and folklore is the most valuable output of this research.

### TikTok — the best documented [V]

TikTok publishes an actual system description. Ranking is a **prediction score model**: for each (user, video) pair it estimates the probability of each interaction type — like, share, comment, favorite, completion, skip — and combines them. Weights aren't disclosed, but TikTok states stronger signals outweigh weaker ones, giving "whether a user finishes watching a longer video from beginning to end" as its example of a heavy signal.

The critical quote: *"Neither follower count nor whether the account has had previous high-performing videos are direct factors in the recommendation system."*

**So "everyone starts equal" is technically true and importantly nuanced.** A zero-follower account's video is scored on the same basis as anyone's. But this is *not* a promise of a bigger initial test pool for new accounts — that specific claim is folklore. And the pool is far more crowded than it was: TikTok video supply grew **+72% YoY** while median views per video fell **~31%** [E]. Same mechanics, much more competition.

TikTok also runs official anti-repetition rules: it will not show two consecutive videos with the same sound or overly similar content. This confirms the platform runs content-similarity detection, which is directly relevant to a multi-brand system generating structurally similar creative.

### Instagram [E/M]

**December 2025 originality update [E]** — corroborated across multiple independent outlets. Reels now explicitly deprioritize content downloaded from another account and reshared, and accounts that are "primarily" non-original may not appear in recommendations at all. Third-party watermarks are actively downranked.

Instagram is now **recommendation-first**: the majority of impressions for larger accounts come from non-followers via interest-based recommendation rather than the follow graph. For a new account this is good news — initial distribution isn't gated by follower count.

**"Sends is the #1 signal" [M]** — universally repeated and attributed to Mosseri, but no verbatim sourced quote was found. Encode it as "sends-per-reach is a top-tier signal to optimize and track," which is safe regardless of exact rank. Don't hard-code the rank claim.

**Stories [M]** — relationship and recency driven, not a discovery surface. Treat Stories as a **retention tool for existing audience**, not a growth channel. This directly contradicts the intuition behind wanting a "stories and reels expert" as a growth role.

### Facebook — be honest about this [E]

Socialinsider, 25 million posts across 130,683 business Pages, Jan 2024–Dec 2025: **average organic engagement rate 0.15%**, flat YoY. By format: Status 0.20%, Albums 0.18%, Reels 0.18%, Images 0.15%, **Links 0.05%**.

Cross-platform, same era, 70M posts: TikTok 2.60%, Instagram 0.48%, Facebook 0.15%. Facebook is roughly **17× below TikTok**.

**Recommendation: treat Facebook as a redistribution channel, not a content investment.** Cross-post the same Reels natively (uploaded, not shared as a link), never as link posts. Do not give Facebook its own bespoke content calendar. The ROI case isn't there, and pretending otherwise wastes generation budget the video line item needs.

### Hashtags — genuinely opposite by platform, and well evidenced [E]

Metricool 2026, disclosed methodology, large samples:

- **TikTok** (2.3M posts / 92K accounts): posts with ≥1 hashtag got **~5% more views and >9% more interactions**. Hashtag-driven traffic grew 114% YoY. Consistent with TikTok's own transparency page listing hashtags as a video-information ranking input.
- **Instagram** (24.3M posts / 375K accounts): posts with ≥1 hashtag got **31.7% fewer views and 33.9% fewer interactions** than platform average.

That is a large-sample, disclosed-methodology finding pointing in the exact opposite direction to standard advice. Encode the platform split.

**"Banned hashtag lists" are folklore [F]** and were checked directly. No platform has ever published one. The claims trace to unverifiable crowdsourced lists and one unlinked 2021 reference. **Do not build blocklist logic from them.** The real, documented risk is generic hashtag stuffing correlating with lower reach on Instagram.

### Captions — the single most actionable evidenced lever [E]

Metricool 2026, both platforms:

- Instagram: question-phrased posts got **+36.7% comments**; posts with an explicit comment-CTA got **+202.8% comments**.
- TikTok: question-phrased posts got **+26.2% comments**.

Comments feed distribution on both platforms per their own stated signals. This is the strongest copy heuristic in the entire research set and should be a standing rule in the copywriter's brief.

No large-sample study was found for optimal caption *length*. Don't hard-code a character count.

### Video length — U-shaped, not "shorter is better" [E]

Socialinsider, 6M TikTok brand videos. Engagement *rate* peaks at **15–30s (6.0%)**, nearly matched at 0–15s (5.9%) and >180s (5.9%). But **median view count** is highest at **120–180s (11,136 median views)**.

The actionable split: **sub-30s optimizes for engagement-rate-driven amplification — right for cold-start accounts where every post must prove itself. 2–3 minutes optimizes for raw reach volume — right once an audience exists that will sit through it.**

Separately [E]: Instagram Reels average watch time reached **8.5 seconds**, doubled YoY. That constrains the useful floor — content needs a real hook to survive past roughly the median attention budget.

Note the tension with Higgsfield's **~15-second per-clip ceiling** — see A4.

### Hooks — directionally real, specifically unsourced [F on the numbers]

Claims like "70% decide within 3 seconds," "84.3% of viral videos use a hook trigger," and retention-bracket multipliers all trace to a single source with no disclosed methodology. **Do not encode the percentages.**

What is safe: the first 1–3 seconds is where the largest single drop-off in a short-video retention curve occurs, and hook quality in that window is causally linked to distribution. This is consistent with TikTok's own statement about completion weighting and with the shape of every published retention curve. Treat exact numbers as illustrative until the system has its own data.

### Cold start [E/F]

**Structurally, new accounts are not penalized.** Follower count isn't a TikTok ranking input; Instagram is recommendation-first. The real bottleneck is getting the first 100–500 genuine engagement events per post, not an algorithmic handicap.

**Cadence [E]** — Buffer, 2.1M Instagram posts across 102K accounts: follower growth rises monotonically with frequency (1–2/wk: +0.12%; 3–5/wk: +0.26%; 6–9/wk: +0.44%; 10+/wk: +0.66%), and reach *per post* rises with it too (+12% at 3–5/wk, +24% at 10+/wk vs baseline). More posting did not cannibalize per-post reach in this dataset. Buffer recommends 3–5/wk as the sustainable sweet spot — **exactly your planned cadence.**

**"Account warming" is folklore [F].** Every source describing it sells warming services. No platform statement or independent study confirms it. The evidenced-adjacent safe version is simply: don't make a new account's first hours look like a bot — no bulk uploads, no identical captions across accounts you control, no immediate external links.

**"0 to 10K in 30 days" case studies are folklore [F]** — self-reported, unverifiable, survivorship-biased. No credible large-sample study of time-to-traction exists. **The system should measure this from its own account cohort rather than importing a benchmark.** This is a genuine evidence gap; say so rather than inventing a target.

**Automated engagement is a documented, enforced violation [V].** Manual and scheduled genuine replies are fine. Automated liking, following, and comment-spraying is explicitly prohibited on TikTok with a real enforcement ladder. Do not build it.

### Measurement [E]

**Use reach-based engagement rate**, not follower-based, wherever the API exposes reach — follower-based ER understates performance for the non-follower-driven distribution that is now the majority mode on IG and TikTok.

**Benchmarks must be tier-relative, not platform-average.** Nowadays Media, 15,000+ creator accounts, Q1 2026:

| Tier | IG static | IG Reels | TikTok |
|---|---|---|---|
| Nano (1K–10K) | 3.5–6% | 5–9% | 9–15% |
| Micro (10K–100K) | 1.5–3.5% | 3–5% | 5–9% |
| Mid (100K–500K) | 1–2.5% | 2–4% | 3–6% |
| Macro (500K–1M) | 0.8–1.5% | 1.5–3% | 2–4% |
| Mega (1M+) | 0.5–1% | 1–2% | 1–3% |

A 2K-follower brand account benchmarked against the platform-wide average will look artificially strong or weak depending on direction. **Classify each account into a tier and re-tier as it grows.**

**Maturation windows [E]** — Metricool: TikTok posts reach **96% of lifetime reach and ~98% of lifetime interactions within 10 days**; Instagram sees most views **within 3 days**. **Do not score, compare, or act on a post before its window closes.** Any earlier judgment is provisional. This single rule prevents a large class of noise-chasing.

**Vanity vs predictive:** likes are the weakest signal referenced in any official documentation. Completion/watch-time, sends/shares, saves and comments are what platforms describe themselves as weighting. **Follower count and raw views are lagging outcome metrics, not optimization targets.**

---

## A4. The generation stack

### Higgsfield — verified, and better than expected [V]

I verified this directly because it was a hard requirement and the secondary sources conflicted.

**There is a real, official developer API.** Docs at `docs.higgsfield.ai`, host `https://platform.higgsfield.ai`, header auth in the form `Authorization: Key {HF_API_KEY_ID}:{HF_API_KEY_SECRET}`, keys issued from `cloud.higgsfield.ai`. The pattern is async: submit a job, receive a `request_id`, then poll or receive a webhook. Outputs retained at least 7 days.

**Official SDKs exist**: `higgsfield-ai/higgsfield-client` (Python, `pip install higgsfield-client`, sync and async, submit/subscribe/status/result/cancel, file-upload helpers) and `higgsfield-ai/higgsfield-js`. Model identifiers look like `bytedance/seedream/v4/text-to-image`. There is also an official **MCP server** at `https://mcp.higgsfield.ai/mcp`.

This means: **integrate directly via the official Python SDK. No aggregator, no browser automation, no ToS risk.** That removes what would otherwise have been the most fragile integration in the system.

Higgsfield is a workflow layer over 30+ models — Nano Banana Pro, Seedance, Seedream, Kling 3, Veo 3.1, plus its own Soul image model — with camera-control presets, character consistency, and lipsync.

**Pricing** [M — cross-checked across trackers, verify live before committing]:

| Plan | Monthly | Annual eff. | Credits/mo | Access |
|---|---|---|---|---|
| Starter | $15 | $15 | 200–270 | Fast/Mini only, Veo 3 blocked |
| Plus | $49–59 | **$39–47** | 1,000–1,200 | Full lineup |
| Ultra | $129–375 | $99 | 3,000 (burst ~9,000) | All models, priority queue |

**Important finding: Starter cannot cover your volume.** ~21 videos/month at 12s average needs roughly 900+ credits against Starter's 200–270. **Plus (~$39–49/mo) is the realistic floor** and doesn't compress further without cutting video volume.

**Rights [V]:** you retain full ownership; commercial use is unrestricted on all tiers including free. All paid tiers are watermark-free (free tier is watermarked). Platform ToS doesn't clear third-party marks, licensed music, or real people's likeness — that stays your responsibility.

**Constraint:** ~15 second per-clip ceiling, some models capping at 10–12s. Native 9:16, image-to-video, and audio/lipsync all supported.

**This ceiling drives a real design decision.** Given A3's finding that engagement rate peaks at 15–30s and reach peaks at 120–180s, single Higgsfield clips land below both optima. The system needs an **assembly layer** that sequences multiple generated shots into a 15–30s cut with pacing, hook placement, captions and music. This is why the "video clipper" role, which you dropped, comes back in a different shape — not as a clipper of source footage, but as an **editor of generated shots**. See B1.

### Images — recommendation

| Model | Cost/image | Text in image | Brand consistency |
|---|---|---|---|
| **Nano Banana Pro** (Gemini 3 Pro Image) | $0.134 (1K/2K), $0.067 batch | **Best in class** — paragraphs, logos, infographics | Strong multi-reference conditioning |
| **Seedream 4.5** | **$0.04 flat, any size** | Moderate | Good subject/color preservation |
| Flux 2 Pro / Kontext | $0.015–0.08 | Weak–moderate | Kontext is purpose-built for "same subject, new scene" |
| Ideogram | $0.03–0.10 | Best pure text specialist | Weak — no character reference |
| Recraft V3 | $0.04 raster / $0.08 vector | Good, native vector | **Brand Style feature: upload brand images, enforce exact hex colors** |
| gpt-image | $0.02–0.19 | Good | Decent |
| **Midjourney** | — | Weak | **No official API. ToS prohibits automation. Avoid.** |

**Recommendation — a three-model split, not one winner:**

- **Seedream 4.5** as the bulk workhorse for carousel and secondary images. Note it's already available *through Higgsfield's own API*, which means one integration instead of two.
- **Nano Banana Pro** for hero graphics and anything where text or logo must render correctly.
- **Recraft Brand Style** optionally, later, if brand-color enforcement across generations becomes a problem worth solving.

### Composite text; don't bake it in

**Generate the background or subject with a model, then composite text, logo and CTA programmatically.** Even the best text-rendering model is probabilistic — misspellings and kerning artifacts recur at scale, and an unattended pipeline cannot tolerate a non-zero per-post chance of garbled text reaching a feed. Programmatic compositing gives 100% brand-font fidelity, is nearly free, and versions cleanly.

Toolchain: **Pillow** for simple overlays or **Satori + resvg** (HTML/CSS → SVG → PNG) for template-driven layouts; **ffmpeg** for video overlays, audio mixing and caption burn-in; **Whisper** locally for transcription at zero marginal cost; **Remotion** if animated caption styling justifies the setup. GIFs derive from the same generated video via ffmpeg rather than a separate generation call.

### Audio — a real trap worth flagging

**TikTok's Commercial Music Library is cleared for TikTok only.** The moment that audio is cross-posted or downloaded for external editing, clearance is gone. Meta's Sound Collection (~14,000 tracks) is cleared for FB/IG commercial use. The full consumer music libraries are **personal-use only for Business accounts** — a real copyright-strike exposure; Sony Music has pursued a cosmetics brand for $50M over exactly this.

**Since your architecture cross-posts one creative to three channels, platform-native audio is structurally unusable.** Use generated or licensed audio you control.

Options: **Suno Pro ($10/mo)** permits commercial use including business social accounts, but carries **no indemnification** — if a rights-holder claims similarity you bear the risk alone. **ElevenLabs** Starter $5/mo or Creator $22/mo for voiceover, commercial rights from Starter up.

### Quality control before publish

Five gates, all cheap:

1. **Vision-model QA** — a cheap multimodal model against a rubric: garbled text, artifacts, warped logos, brand-color match. A few dollars/month at this volume.
2. **Aesthetic scoring** — CLIP-based predictor for a 1–10 gate on low-effort output.
3. **Safety/NSFW filter** — a moderation API as a hard pre-publish gate, sub-cent per check.
4. **Duplicate detection** — perceptual hashing (`imagehash`, pHash/dHash) against a rolling window of recent posts per asset. This is also the compliance control for A1's "don't converge on a template" requirement.
5. **Spec validation** — `ffprobe` against a hard-coded spec table: 9:16, 1080×1920, H.264+AAC, duration and file size within platform limits.

---

## A5. The learning loop — the honest version

This is the intellectual core of what you asked for, and it is the section where the research pushed back hardest. Read this one properly; it changes what the system should promise.

### Five findings that constrain the design

**1. At 3–5 posts/week you cannot reliably attribute variance to content decisions.** Social engagement is heavy-tailed — power-law with tail exponent **α ≈ 1.8–2.35** across platforms. Instagram's exponent *worsened* from ~2.1 (2021) to ~1.84 (2024) as distribution became more algorithmic. With α near 2, variance is enormous and the central limit theorem converges very slowly. One viral post dominates any rolling average, and that's a measurement artifact, not evidence the other posts failed.

Detecting even a *large* creative effect on a metric with this variance needs roughly **60–150+ observations per arm**. At your cadence one variant reaches n=60 after **4–8 months**, and only if repeated consistently — which conflicts with the creative diversity requirement.

**Conclusion: do not build per-post significance testing. It will either never trigger, or get its threshold lowered until it fires on noise. Both are failure modes.**

**2. Agents rewriting their own prompts works — under tight methodology only.** GEPA (2025, ICLR 2026 oral) is the state of the art and is specifically designed for the low-sample regime you're in: it beat RL-based prompt optimization by ~6% average using **up to 35× fewer rollouts**. Critically it does **not** greedily overwrite the best prompt — it maintains a **Pareto frontier of non-dominated candidates** that each win on different validation slices. That's the mechanism that prevents collapse into a single brittle overfit prompt.

Naive self-rewriting degrades. This is documented: LLM self-correction is unreliable without external verification (TACL 2025 critical survey; ICLR 2025 on self-verification limits) — models frequently cannot tell whether their own edit made things better, and self-critique rationalizes as easily as it fixes. Separately, "When 'Better' Prompts Hurt" shows evaluation-driven prompt iteration can *regress* on held-out data while looking like improvement on the iteration set.

**Four requirements follow, and all four are mandatory, not best-practice:** (a) rewrites are triggered by **external measured KPI data**, never by an agent's self-assessment; (b) proposals come from reflection but are **validated on held-out data**, never the same posts that motivated them; (c) **multiple candidates are kept alive**, not one evolving state; (d) every change is **reversible**.

**3. Per-agent credit assignment is genuinely unsolved.** 2025–2026 research finds attribution is **protocol-dependent** — the same agent's importance score changes depending on whether you measure by ablation, introspective removal, or model replacement, and these methods **disagree substantially**. Worse: introspective removal (the cheap LLM-judge option, the only one affordable here) showed **negative R² against ground-truth ablation in hierarchical CMO-led topologies**. It can be actively misleading, not merely noisy.

**Conclusion, stated plainly: do not regress post KPIs back onto individual agents as the primary scoring mechanism. Score each agent on process and input KPIs it fully controls.** Use coarse leave-one-out outcome checks quarterly at most, as calibration — never as the weekly signal. This is the single most important scope limit in the design.

**4. Unconstrained engagement optimization is empirically worse, even at engagement.** Immorlica, Jagadeesan & Jin, "Clickbait vs. Quality," WWW 2024, validated on real Twitter data: pure engagement optimization can perform **worse than a random-recommendation baseline** on user utility, and can **underperform quality-based optimization on realized engagement itself** once incentive dynamics are accounted for. This is a formal result confirmed empirically, not a slippery-slope warning. Guardrails are load-bearing.

**5. Therefore the system's real product is not "an AI that discovers the winning formula."** It is a disciplined instrumentation, hypothesis-tracking and slow-learning pipeline with strong anti-degeneracy rails, honest about what it knows, compounding small validated edges over months. Built that way it works. Sold to yourself as the former, it will produce confident-sounding strategy prose that never gets disconfirmed.

### What to build instead

**Bandits over A/B tests, with attributes as arms.** You never repeat the same post, but you do repeat *attribute combinations*. Treat hook type, format, topic cluster, CTA style and time block as the arms of a contextual bandit; every post is one pull returning evidence for the combination it used. Thompson sampling composes naturally with the next piece.

**Bayesian hierarchical pooling.** No single channel accumulates enough data alone. Model each channel's response to an attribute as drawn from a shared platform-level and global distribution, so a channel with 12 posts borrows strength from every other channel's evidence on the same attribute, while genuinely channel-specific effects still surface. The key property is **shrinkage** — thin data gets pulled toward the pooled estimate; consistent data gets trusted on its own.

**This is the single most important statistical decision in the whole design, and it is the reason running multiple assets is a statistical asset rather than just a business one.**

**Score percentiles, not counts.** A post's score is not "12,400 views," it is "78th percentile of this channel's Reels in the trailing 90 days." Log-transform counts before averaging; winsorize the top 1–5% before computing trend metrics. Track **two** metrics that sometimes conflict: a robust central metric *and* a **breakout rate** (% of posts exceeding the 90th percentile of trailing history) — because optimizing the median alone systematically suppresses the risk-taking that produces breakouts.

**Tag attributes at creation, and decorrelate them deliberately.** Naive regression on organically-produced posts is badly confounded. Every post gets a fixed-schema tag set *before* publishing. And the calendar should be partially constructed as a **fractional factorial design** so attribute combinations are decorrelated — don't let question-hooks always land on Tuesdays. This costs creative freedom and is the only way to get valid attribute-level reads.

**Detrend and cross-check for platform noise.** Percentile-relative scoring absorbs account-growth drift automatically. Track each channel's own 30-day rolling median as a time series and flag step-changes — when one is detected, **freeze strategy updates for that channel for a cycle** rather than attributing a platform shift to a content decision. And use the portfolio: a simultaneous drop across unrelated assets on the same platform is overwhelmingly platform-side.

### Guardrails, concretely

**Composite objective, never raw engagement.** A brand-safety floor as a hard gate — failing content is excluded from the reward pool entirely, not down-weighted. Negative signals (unfollows, "see less often," negative-sentiment ratio, reports) with **veto power** over reinforcing an otherwise high-engagement post. And the same winsorization applied to the *reward* signal, so one clickbait-adjacent spike can't drag strategy toward it.

**Enforced exploration floor: 15–25% of weekly posts** must use attribute combinations the model is *not* confident about, as an auditable calendar quota rather than a sampling-algorithm discretion that can be quietly starved as confidence grows.

**Diversity as a tracked metric.** Format/topic/hook entropy over trailing 30 and 90 days per channel, with a floor that triggers active novelty injection. Recall from A1 that this is also a **compliance control** — template convergence is the specific pattern Instagram's originality push and YouTube's monetization policy target.

**Minimum evidence: ~20–30 observations** of the relevant attribute before any strategy change, calibrated from that attribute's own observed variance rather than a fixed constant. Every stored learning is a **posterior with a credible interval**, never a point claim: "question-hooks: 63% probability of beating average, 90% CI [51%, 74%], n=34" — not "question-hooks work." Below ~80% posterior it's a hypothesis to keep testing, not a rule to apply.

**A single bad post never triggers a rewrite.** It can trigger scrutiny and exploration; the rewrite gate needs accumulated evidence.

**Symmetric promotion and demotion bars.** A challenger strategy is demoted on the same evidence threshold that promoted it. Asymmetry biases the system toward accumulating bad changes. Log rollback frequency as a health metric of the proposal process — near-zero means the bar is too high to ever learn.

---

# PART B — RECOMMENDED SYSTEM DESIGN

## B1. The agent roster

You proposed: designer, copywriter, social media manager, trends expert, growth expert, video clipper, stories/reels expert, SEO expert. Here is what the research says to change and why.

The test applied to each: **an agent is justified only when it needs (a) a persistent domain strategy that survives across cycles, (b) its own KPIs distinct from another agent's, and (c) genuine judgment.** Otherwise it's a skill inside an agent that does meet the bar. Every extra agent multiplies coordination cost — Anthropic's own measurement is that multi-agent systems consume roughly **15× the tokens of a chat interaction** — so the roster should be as small as the work allows and no smaller.

### Standing agents — seven

**CMO.** Portfolio strategy, arbitration between specialists, budget allocation across assets, ownership of the optimization cycle. *Exclusive:* the top-of-cascade strategy document and final sign-off on strategy pivots. *KPIs:* portfolio north-star trend (quarterly), allocation quality (did attention shifted to an asset precede that asset improving), guardrail adherence, cadence discipline (were slow changes actually evidence-gated). Scored as a portfolio manager, not a content producer.

**Social Media Manager** (one per asset). Translates brand strategy into a channel-specific calendar and format mix. *Exclusive:* the calendar and publish queue, format allocation across post/story/reel/carousel. *KPIs:* cadence adherence, on-time publish rate, and — importantly — **experiment-design compliance**: were the decorrelation constraints from A5 actually honored, or did the calendar quietly collapse into convenience.

**Copywriter.** The brand's written voice, hooks, captions, video scripts, and reply tone rules. Absorbs discoverability: keyword-aware captions, spoken-word and on-screen-text keywords. *KPIs:* engagement rate by copy variant, comment rate (the +203% comment-CTA finding lives here), on-brand-voice rubric score.

**Art Director.** Visual identity, template system, image generation briefs, cover and thumbnail selection, brand-consistency enforcement. *KPIs:* save rate, share rate, scroll-stop proxy, brand-consistency score, and **visual diversity entropy** — this agent owns not converging on a template.

**Video Producer.** This is your "video clipper," redefined. Because Higgsfield caps at ~15s per clip while engagement peaks at 15–30s, the job is not clipping source footage — it is **assembling generated shots into a cut**: shot sequencing, pacing, hook placement in the first 1–3 seconds, caption styling and burn-in, music sync, 9:16 framing, cover-frame selection. *KPIs:* average % watched, retention curve shape (early drop-off), completion rate. This is the **best-instrumented role in the system** — video analytics give granular within-asset signal that no other role gets.

**Growth & Analytics.** Merges your "growth expert" with the analytics function nothing else owned. *Exclusive:* KPI scoring for every post and every agent, bandit posterior maintenance, experiment design and the decorrelation constraint layer, discoverability measurement. *KPIs:* net follower growth quality-adjusted (penalizing churn), profile-visit-to-follow conversion, **non-follower reach share** (this is where the SEO domain gets its metric), and scorecard timeliness. This agent is the **independent scorer** — it grades others' work; agents never grade themselves.

**Community Manager.** All direct audience interaction: comment replies, DMs, moderation, sentiment monitoring, escalation. Absent from your list and the biggest gap in it — every real social org has this as a first-class role, and it matters more, not less, in an autonomous system where unanswered comments accumulate. *KPIs:* response time, response-driven engagement lift, sentiment ratio, escalation rate. Hard constraint: **replies only, never automated outbound liking or following.**

### Research — promoted to a stage, not demoted from an agent

You asked for a "trends expert." The research says no real org staffs trends as a standing role with its own KPIs — it's an input everyone consumes. But given research is your stated top priority, the right move isn't to fold it into someone's job. It's to **make research its own pipeline stage with a fan-out of parallel context-isolated scouts**, spun up per cycle and discarded:

- **Competitor scout** — tracked competitor accounts, outlier scoring, new-post capture
- **Pattern scout** — five-layer tagging of high-outlier creative, vision-model analysis of top-performing frames and covers
- **Trend/velocity scout** — Creative Center, sound and hashtag acceleration, the 48h-vs-30d ratio
- **Own-performance analyst** — your own historical data as a first-class research source, which matters especially for the assets that already have a following

Context isolation is the point: a scout can read hundreds of competitor posts without any of that accumulating in the CMO's context. Only its structured findings return.

This gives you *more* research capability than a trends-expert agent would, not less.

### Folded in as skills, not agents

**SEO** → Copywriter (keyword-aware captions, spoken and on-screen text) + Growth (non-follower and search-driven reach as a tracked KPI). The research found no social org that staffs SEO separately, and on these three platforms there is no discovery surface with its own strategy — it's caption and audio keywords, which the copywriter already writes. The domain keeps an owner and a metric; it just doesn't need a seat.

**Stories and Reels format mechanics** → SMM (format allocation) + Art Director and Video Producer (execution). And note A3's finding: **Stories are a retention surface, not a growth channel.** A "stories and reels growth expert" would be optimizing for something Stories don't do.

**Brand safety and compliance** → **not an agent at all, a deterministic `PreToolUse` hook on the publish tool.** Banned terms, platform policy patterns, required AI disclosure, spec validation, idempotency. These are allow/deny checks, and the one stage where autonomy without a gate is genuinely risky. A hook always runs; an agent can be talked out of things.

**All of this is reversible.** If after a few cycles you want a standing trends agent or a separate SEO agent, the roster is a Python dict — adding one is a config change, not a rewrite.

---

## B2. Pipeline — your seven stages, made concrete

The important structural point: **not every stage needs multi-agent deliberation.** Stages 1–2 are infrequent, high-value, and genuinely benefit from fan-out. Stages 3–5 run several times a week per channel and should be **deterministic workflows calling specialists as bounded functions** — otherwise cost scales as post volume × 15×.

### Stage 1 — Research (weekly per asset)

Fan-out of context-isolated scouts. Writes structured rows to `research_findings`, `competitor_posts`, `trend_signals`. Outlier scoring and five-layer tagging applied here. Nothing returns as prose; everything returns as schema-validated objects.

### Stage 2 — Strategy (monthly, cascading; emergency re-run on a step-change)

Top-down: CMO portfolio strategy → asset strategy → channel strategy → each specialist's domain strategy. Two non-negotiable properties:

**The CMO's output is binding constraints, not narrative.** Hierarchical-planning research (HiPlan) shows both levels are necessary: remove the top-level guide and specialists drift off-brand; remove step-level adaptation and they can't react. A paragraph specialists "keep in mind" produces drift. A small set of hard constraints and KPIs does not.

**Every strategy must contain falsifiable, KPI-tied hypotheses.** "If we shift to result-first hooks on TikTok, saves-per-reach rises above the 60th percentile within 6 weeks" — not open-ended narrative. A 2026 study covered by HBR found LLMs produce **"trendslop"** when asked for strategy: polished, authoritative, buzzword-laden advice that is interchangeable across situations. The defense is structural: if a strategy contains no disconfirmable claim, Stage 6 has nothing to test and the system will generate plausible strategy prose forever without ever being wrong.

**Critique is rubric-bound, not open debate.** After the draft, each specialist reviews it **only against their own domain's constraints** and flags conflicts. This is the evaluator-optimizer pattern, and it resists the documented sycophancy failure mode — agents agreeing with whoever asserted first — without the cost and latency of multi-round debate.

### Stage 3 — Tactics (monthly, with weekly adjustment)

Each specialist emits structured tactic objects: target KPI, mechanism, evidence citation, evaluation window. Growth overlays the **decorrelation constraint layer** so the resulting calendar is partially factorial. The exploration quota (15–25%) is allocated here, as explicit calendar slots.

### Stage 4 — Generation (per post, deterministic)

Copywriter → hook + caption + script. Art Director → image brief. Video Producer → shot list and edit spec. Generation calls fire. Compositing layer burns in text, logo, captions. Five QA gates run. Attribute tags are written **before** publish, not inferred after.

### Stage 5 — Publish

Approval gate → idempotent publish → AI disclosure flag set → C2PA metadata already embedded at generation.

The approval gate is **per-asset and graduating**: every post queued at launch; an asset auto-graduates to unattended once its rolling quality-gate pass rate and human-approval rate both hold above threshold for a defined number of cycles; any safety-gate failure or a manual rejection demotes it back. The graduation criteria live in code, not in a prompt.

### Stage 6 — Measure (gated on maturation window)

**Nothing is scored before its window closes — 10 days TikTok, 3 days Instagram.** Then: normalized percentile score, composite objective applied, bandit posteriors updated with the post's tagged attributes, agent input-KPI scorecards refreshed by Growth.

### Stage 7 — Optimize (cadence pyramid)

| Cadence | Level | What changes | Mechanism |
|---|---|---|---|
| 24–72h | Post | Safety pull only, never strategy | Triage |
| Weekly | Tactic | Which hooks/formats/CTAs to favor, time blocks | **Retrieval + structured rule files** |
| Monthly | Channel | Promote/demote challenger strategies, diversity check, platform step-change check | Held-out validation |
| Quarterly | Strategic | Positioning, pillar mix, agent charters, LOO calibration | **Prompt rewriting, human sign-off** |

**Each cadence is set by when its input data actually stabilizes**, not by org-chart preference. And the mechanism differs by level deliberately: weekly learnings reach the next cycle through **retrieval and rule files** (auditable, cheap to roll back, supports multiple live hypotheses); only quarterly, well-validated changes touch an agent's actual instructions, because prompt rewriting carries the highest drift risk.

---

## B3. Governance — what agents may and may not change

| Layer | Contents | Who changes it | Cadence |
|---|---|---|---|
| **Immutable** | Brand voice and values; legal and platform-ToS rules; the composite-KPI *formula structure* (weights move within bounds, but the safety floor and negative-signal veto cannot be removed); minimum-evidence thresholds; the exploration floor; the spend cap | **Human only** | Rare |
| **Slow-revisable** | Channel positioning, audience definition, content-pillar mix, agent role charters | CMO proposes → human approves; auto-approves after N cycles of consistent held-out validation | Monthly/quarterly |
| **Fast-revisable** | Hook/format/CTA preferences, posting time blocks, topic selection | Specialists, evidence-gated | Weekly |
| **Continuous** | Actual copy and creative within current strategy | Copywriter / Art Director / Video Producer, freely | Per post |

This split is what makes it impossible for the system to Goodhart its own safety rails. The immutable layer is the thing agents cannot reach.

**Spend cap enforced in code, not prompt.** A `cost_ledger` table receives every `ResultMessage.total_cost_usd` and every generation-API charge, tagged by asset and agent role. A guard function queries the rolling sum before launching any pipeline stage and refuses to proceed past the cap. Plus `max_budget_usd` on each SDK query as a second net against a single runaway subagent tree. "The CMO's cap is enforced" then means a database query gating a function call — literally true rather than aspirational.

**Subagent fan-out capped explicitly.** `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH` and `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS` are required config, not hardening. Anthropic's own production system saw agents spawn 50+ subagents for simple queries.

---

## B4. Runtime architecture

| Decision | Choice | Why |
|---|---|---|
| Orchestration | **Plain Python state machine + APScheduler over SQLite** | Durability comes from the DB, not the scheduler. ~200 lines, debuggable by reading SQL. Temporal/Celery/Prefect/Dagster all add a second service to keep alive for a single-operator system. |
| OS runtime | **Native Windows + NSSM-wrapped service** | WSL2 doesn't reliably auto-start on boot without a Windows-side bootstrap — two layers of reboot risk. Docker Desktop has a documented history of hanging after Windows Update. A Windows Service is the OS's own "start on boot, restart on crash" primitive. |
| Database | **SQLite in WAL mode**, single writer | One writer + concurrent readers covers "service writes, dashboard reads." Route dashboard-initiated writes through an internal API call rather than a second writer. |
| Search | **FTS5 + structured tags**; add **sqlite-vec** only if semantic retrieval proves necessary | Corpus is thousands of rows, not millions. A separate vector DB is a second store to keep in sync for no benefit at this scale. |
| Dashboard | **FastAPI + HTMX + Jinja2** | Small conventional surface area that an AI agent maintains well. Streamlit's rerun model is wrong for transactional approvals; React adds an API boundary for an approve/reject queue that doesn't need one. |
| Remote access | **Tailscale** | Nothing public to secure. Free tier covers a single operator entirely. Add Cloudflare Tunnel later only to show someone the dashboard without installing Tailscale. |
| Approvals | **Telegram bot primary**, dashboard secondary | Inline Approve/Reject buttons from a lock-screen notification is the fastest possible loop. The dashboard is for bulk review, metrics and cost oversight, not the moment-to-moment decision. |
| Secrets | **`keyring` → Windows Credential Manager** (DPAPI) | OS-level encryption at rest, no extra service. |
| Observability | **Log `ResultMessage` fields into an `agent_runs` table** | At this scale application logging beats standing up an OTEL stack. Wire OTEL later only if debugging gets genuinely hard. |

### Agent SDK specifics that matter

**One session per pipeline stage, not one long-lived session per brand.** Sessions are conversation history; application state belongs in the database. Use `resume` only for genuine within-stage follow-ups. Never resume a week-old session.

**Permission mode: `dontAsk` plus an explicit allowlist.** A `default`-mode agent in a headless process **stalls forever** waiting on a callback nobody will answer — a commonly reported failure. Never `bypassPermissions` for anything with external side effects; reserve it for fully sandboxed analysis subagents if at all.

**Publish, spend and delete tools are hook-gated, not allowlisted.** Allowlisted tools skip the permission callback entirely; `PreToolUse` hooks always run first. That's where the idempotency check and the safety gate live.

**Structured output everywhere**, schema-generated from Pydantic models so the same class validates the response and types the orchestration code. Target JSON Schema draft-07. Handle `error_max_structured_output_retries` as a stage failure routed to the dead-letter path, not a crash.

**Model per role** — current pricing [V]: Opus 5 $5/$25, Sonnet 5 $2/$10, Haiku 4.5 $1/$5 per million tokens. Cache reads are 0.1× input; 5-minute cache writes 1.25×, 1-hour 2×.

- CMO, SMM, Growth, Copywriter → **Sonnet 5**; escalate the CMO to Opus 5 for quarterly strategy resets only
- Art Director, Video Producer (these mostly orchestrate generation APIs) → **Haiku 4.5**
- Classification, tagging, moderation, safety gate → **Haiku 4.5**

**Prompt caching structure:** static content first (brand context, tool definitions, role prompt), variable content last (this cycle's findings, this post's task). With multiple cycles per day across several assets, the 1-hour cache tier usually beats the 5-minute tier.

### The Windows question — one recommendation against your answer

You chose desktop-only. I'd push back on a specific slice of it, and then it's your call.

Five things that will bite around month three: a Windows Update reboot at 3am mid-cycle; Chromium memory creep degrading scraping after weeks of uptime; the home IP accumulating rate-limit reputation; **no remote power-cycle if the desktop locks up**; and an ISP or router outage taking down the system *and* your ability to be paged about it, simultaneously.

**Suggested split: a $6–12/month VPS runs the control plane** — scheduler, database, dashboard, Telegram bot, pipeline orchestration. **The desktop runs only the scraping worker**, polling the VPS for jobs over Tailscale, so it never needs an inbound port. That moves "reboots reliably" to someone whose job it is, for about 3% of your budget, and keeps the approval path alive when the desktop isn't.

If you'd rather stay desktop-only, that's workable — but then the **state-machine resume design becomes mandatory rather than nice-to-have**, because Windows Update will reboot that machine without asking.

Regardless of split: `powercfg /change standby-timeout-ac 0` and `hibernate-timeout-ac 0`; recycle the Chromium process every N jobs rather than running one context for weeks; run scraping as a **separate worker process** from the orchestrator so a browser crash doesn't take down the scheduler; cap concurrent browser contexts at 1–2.

---

## B5. Data model

```
assets(id, slug, name, vertical, audience, goal, voice_ref, status, created_at)
channels(id, asset_id, platform, handle, follower_tier, autonomy_level, status)
accounts(id, channel_id, credential_ref, token_expires_at, status)

-- research
competitors(id, asset_id, name, platform_handles, median_views, last_scraped_at)
competitor_posts(id, competitor_id, platform, url, captured_json,
                 outlier_score, tags_json, posted_at, scraped_at)
research_findings(id, asset_id, source_type, source_url, summary, tags,
                  confidence, discovered_at, agent_run_id)
trend_signals(id, platform, kind[sound|hashtag|format|topic], identifier,
              uses_48h, uses_30d, velocity_ratio, stage[rising|peak|saturated],
              detected_at)

-- strategy (versioned)
strategies(id, asset_id, channel_id NULL, level[portfolio|asset|channel|domain],
           version, parent_version_id, constraints_json, hypotheses_json,
           status[draft|challenger|active|superseded|rolled_back],
           created_by_agent, evidence_refs, created_at)
tactics(id, strategy_id, owner_agent, description, target_kpi, mechanism,
        eval_window_days, status, created_at)

-- content
content_items(id, asset_id, tactic_id, uuid UNIQUE, kind, planned_for,
              is_exploration BOOL, status, created_at)
content_attributes(content_item_id, hook_type, format, topic_cluster,
                   cta_type, length_bucket, time_block, uses_trend_audio,
                   template_id, story_type)  -- written BEFORE publish
                   -- story_type added 2026-10-28 (migration 038): reel story
                   -- type, video only; nested, so audited on video rows only
content_variants(id, content_item_id, label, asset_path, caption_text,
                 generation_job_id, qa_json, is_selected)
generation_jobs(id, variant_id, provider, model, request_json, cost_usd,
                status, started_at, completed_at, error)

-- publish & measure
approvals(id, content_item_id, requested_at, decision, decided_at,
          decided_via[telegram|dashboard|auto], notes)
publications(id, content_item_id, channel_id, idempotency_key UNIQUE,
             platform_post_id, ai_disclosed BOOL, status, published_at, error)
metrics_timeseries(id, publication_id, metric_name, value, collected_at)
post_scores(publication_id, matured_at, percentile_rank, composite_score,
            breakout BOOL, negative_signal_flag)

-- learning
posteriors(id, scope[global|platform|channel], attribute, value,
           alpha, beta, n_obs, updated_at)
playbook(id, asset_id NULL, scope, hypothesis, posterior_prob, ci_low, ci_high,
         n_obs, status[hypothesis|validated|deprecated],
         first_validated_at, last_reaffirmed_at)     -- FTS5 indexed
experiments(id, asset_id, hypothesis, design_json, status,
            started_at, concluded_at, result_json)
agent_scorecards(id, agent_role, asset_id, period, kpi_json, verdict, created_at)

-- ops
agent_runs(id, stage, agent_role, asset_id, model, tokens_in, tokens_out,
           cost_usd, duration_ms, session_id, outcome, created_at)
cost_ledger(id, asset_id, agent_role, provider,
            category[llm|generation|scraping|infra], amount_usd, ref_id,
            recorded_at)
pipeline_runs(id, asset_id, pipeline_type, status, started_at,
              heartbeat_at, completed_at, error)
pipeline_stages(id, run_id, stage_name, status, started_at, heartbeat_at,
                completed_at, output_json, retry_count, error)
dead_letter(id, stage_id, error_payload, surfaced_at, resolved_at)
```

Three properties worth noting: `strategies` is fully versioned with a parent chain and evidence references, so rollback is a data operation rather than a re-derivation; `publications.idempotency_key` makes double-posting structurally impossible; and `content_attributes` is written before publish, which is what makes the causal analysis in A5 valid rather than retrofitted.

**The outbox pattern for publishing:** write "intent to publish" in the same transaction that marks content approved. A separate publisher reads approved-but-unpublished rows and calls the platform API. A crash between those steps is always recoverable by rescanning, never ambiguous. Where the platform allows it, check for an existing post matching the idempotency key before retrying.

---

## B6. Repository structure

```
media-system/
├── config/
│   ├── assets/{slug}/           # per-asset: voice.md, constraints.yaml, brand_kit/
│   ├── invariants.yaml          # the IMMUTABLE layer — agents cannot write here
│   └── settings.py              # budget caps, model map, thresholds
├── agents/
│   ├── definitions.py           # AgentDefinition dict for the 7 standing roles
│   ├── scouts.py                # ephemeral research subagent definitions
│   ├── prompts/                 # versioned role prompts
│   └── schemas.py               # Pydantic models per role's structured output
├── orchestrator/
│   ├── state_machine.py         # pipeline_runs/stages driver + resume
│   ├── scheduler.py             # APScheduler registration
│   ├── reaper.py                # stale-run recovery
│   └── stages/
│       ├── research.py  strategy.py  tactics.py  generation.py
│       └── approval.py  publish.py   measure.py  optimize.py
├── learning/
│   ├── scoring.py               # percentile, winsorize, composite objective
│   ├── posteriors.py            # Thompson sampling + hierarchical pooling
│   ├── doe.py                   # decorrelation constraints, exploration quota
│   ├── playbook.py              # retrieval into agent context
│   └── promotion.py             # challenger validation, rollback
├── tools/
│   ├── research/                # nodriver scrapers, Creative Center, YT, Trends
│   ├── generation/              # higgsfield.py, images.py, audio.py
│   ├── compositing/             # pillow/satori overlays, ffmpeg, captions
│   ├── platforms/               # meta.py, tiktok.py — idempotent publish
│   ├── qa/                      # vision QA, phash dedup, spec validation
│   └── hooks/                   # PreToolUse guards: publish, spend, delete
├── worker_scraper/              # separate process; recycled browser pool
├── db/                          # schema.sql, migrations, single-writer access
├── dashboard/                   # FastAPI + HTMX + Jinja2
├── notify/                      # telegram_bot.py (approvals), ntfy fallback
├── ops/                         # nssm install, powercfg, backup, health checks
└── tests/
```

**`config/invariants.yaml` is the load-bearing file.** It holds the immutable layer from B3, and no agent has write access to it. If an agent can edit that file, the governance model is decorative.

---

## B7. Critical path, risks, and what to do first

### The one thing on the critical path

**Start the TikTok audit now, in parallel with everything else.** It gates public posting, needs a public website with Privacy Policy and ToS before you can even submit, has multi-week review latency, and carries real rejection risk on the "not for personal use" criterion. Nothing else in this project has a 3–6 week external dependency.

Two mitigations worth taking:

1. **Build the public site early.** It's needed for the audit regardless and takes a day.
2. **Consider a third-party bridge for TikTok only** while your own app is in audit. Providers publish through their own pre-approved apps, so you inherit their approval. Zernio (~$6/account at 3–10 accounts) is materially cheaper than Ayrshare ($149/mo entry) at your scale, though newer and less proven. Cut over to your own API once audited, or keep the bridge if the fee beats maintaining TikTok's rotating refresh tokens yourself.

### Ranked risks

| Risk | Severity | Mitigation |
|---|---|---|
| TikTok audit rejection or delay | **High** | Start now; frame as an agency system; third-party bridge as fallback |
| Token lifecycle breaking silently | **High** | TikTok's access token expires **daily** with a single-use rotating refresh token — persist the rotated token transactionally and alert same-day on any refresh failure. A pre-flight auth check before every scheduled post, paging on failure. |
| The loop producing confident nonsense | **High** | Falsifiable hypotheses required in every strategy; minimum evidence thresholds; independent scorer; symmetric promotion/demotion |
| Template convergence | **Medium-High** | Both a quality and a **compliance** issue. Diversity entropy floor, phash dedup, exploration quota |
| Windows desktop reliability | **Medium** | Hybrid VPS split, or mandatory state-machine resume |
| Scraper breakage | **Medium** | Selector-first with LLM self-heal; weekly canaries; Creative Center reduces dependence |
| Home IP flagged | **Medium** | Identity isolation; residential proxies for scraping only |
| Cost overrun | **Low** | Ledger + circuit breaker + per-query cap |
| Meta App Review | **Low** | Development Mode with Tester roles avoids it entirely |

### Cost model

Scenario: **3 assets × 4 posts/week, generated once per asset and reformatted for three channels** — not generated three times. That distinction roughly triples video spend if you get it wrong, and cross-posting one creative is also better brand practice. About 52 unique pieces/month: ~21 videos, ~90 images, a few text-only.

| Line | Monthly |
|---|---|
| Higgsfield Plus (annual billing) | $39–49 |
| Images — Seedream bulk + Nano Banana Pro heroes | $5–13 |
| Claude API — Sonnet-dominant mix, 7 roles, caching applied | $60–150 |
| Audio — Suno Pro and/or ElevenLabs Starter | $0–15 |
| Residential proxies | $5–20 |
| VPS (if hybrid) | $6–12 |
| Object-storage backup | $2–10 |
| **Subtotal** | **$117–269** |
| + 25% retry/regeneration buffer | **$146–336** |

**Fits inside $150–500 with room for a fourth asset.** Video is the dominant line in every configuration — the budget is a function of video volume and Higgsfield tier, not of the agent team. LLM inference is not what threatens the ceiling.

The one number to re-check live: Higgsfield's per-model credit costs, since the tier math is the load-bearing assumption.

### Phased build

**Phase 0 — Foundations (week 1).** Repo, config, SQLite schema, state machine, scheduler, cost ledger, Telegram bot, Tailscale, NSSM service. *Milestone: a pipeline that runs on schedule, survives a reboot, and pages you.* In parallel: TikTok website + audit submission, Meta app + Tester roles.

**Phase 1 — Publish path (week 2).** Meta and TikTok publish tools, idempotency, AI disclosure, spec validation, metrics collection. *Milestone: post a manually-written item to all three channels and pull its metrics back three days later.* Everything upstream is worthless until this works.

**Phase 2 — Generation (week 3).** Higgsfield SDK, image provider, compositing, captions, QA gates. *Milestone: one fully machine-generated post through the approval gate to publish.*

**Phase 3 — Research (week 4).** Creative Center, nodriver scrapers with self-heal, outlier scoring, five-layer tagging, velocity detection. *Milestone: a weekly research digest per asset that you'd actually read.*

**Phase 4 — Agents (weeks 5–6).** Seven roles, strategy cascade with rubric-bound critique, tactics with decorrelation. *Milestone: a full cycle from research through strategy to a published calendar.*

**Phase 5 — Learning (weeks 7–8).** Scoring, posteriors, hierarchical pooling, playbook, challenger promotion, agent scorecards, rollback. *Milestone: a strategy change that is triggered by evidence, validated on held-out data, and reversible.*

**Phase 6 — Graduation.** Dashboard, autonomy graduation criteria, health monitoring, backups.

**Deliberately in this order:** the publish path is proven before anything upstream is built, and the learning loop comes last because it needs accumulated real data to be anything other than untested code.

---

## B8. Asset onboarding schema

Fill one per brand. The system is asset-agnostic, so this doesn't block the build — it blocks the first real cycle.

```yaml
slug:              # short id, used for paths and DB keys
name:
vertical:          # what space this operates in
audience:          # who, specifically — demographics, interests, where they already are
goal:              # installs | awareness | community | sales | wishlists
north_star_metric: # the one number that means this asset is working
channels:          # which of facebook | instagram | tiktok, and existing handle if any
existing_following: # per channel; null if new
voice:             # 3–5 adjectives + two "we never say this" examples
visual_identity:   # palette, type, logo files, reference imagery
content_pillars:   # 3–5 recurring themes (initial guess; the CMO will revise)
competitors:       # 5–15 handles to track — the single most valuable input here
constraints:       # legal, age-rating, claims you cannot make, topics off-limits
monthly_budget_cap: # this asset's slice of the total
```

The competitor list is worth real effort. Stage 1's outlier scoring is only as good as the accounts it's scoring against, and a well-chosen set of 10 competitors in the same niche is worth more than any amount of generic trend data.

---

# PART D — THE CLAUDE CODE BUILD PROMPT

> **Superseded.** This part was written before the GSD methodology was in play. The
> project uses GSD (`gsd-core`), so the kickoff lives in **`GSD_KICKOFF.md`** in this
> same folder — it drives `/gsd-new-project`, seeds REQ-001…REQ-012, defines the seven
> GSD phases, and specifies three spikes to run before phase work begins. Use that.
> Part D is kept below only as the plain-instruction fallback if GSD is ever dropped.


Paste everything between the markers into Claude Code in `C:\Users\dangh\Projects\media`, with this document present in the repo root as `MEDIA_SYSTEM_BRIEF.md`. The prompt is deliberately short and points back here for detail — a prompt that restates the research would be worse, not better, because it would drift out of sync with the source.

---

```
=========================== BEGIN PROMPT ===========================

You are building an autonomous multi-brand social media system in this repository.

READ FIRST: `MEDIA_SYSTEM_BRIEF.md` in the repo root, in full, before writing any
code. It contains the research this design rests on, the decisions already made,
and the reasoning behind constraints that will look arbitrary otherwise. When you
disagree with something in it, say so and cite what changed your mind — do not
silently deviate. Part B is the design. Part B7 is the phase plan you will follow.

## What this system is

A CMO-led team of AI agents that researches, plans, creates, publishes and
optimizes social content for multiple independent brand "assets" across Facebook,
Instagram and TikTok. Seven pipeline stages: research → strategy → tactics →
generation → publish → measure → optimize. Runs unattended on a schedule.

## The build order is not negotiable

Follow the phases in Brief §B7. Phase 1 (the publish path) must work end to end
before you build anything upstream of it. A system that generates beautiful
content it cannot publish is worth nothing, and every phase after 1 is easier to
debug once posting is proven. The learning loop is last because it needs real
accumulated data to be anything other than untested code.

At the end of each phase, stop and report: what works, what you verified, what
you could not verify, and what you would change in the plan. Do not roll into the
next phase without that checkpoint.

## Stack (decided — Brief §B4)

Python. Claude Agent SDK. SQLite in WAL mode, single writer. APScheduler plus an
explicit state machine in `pipeline_runs`/`pipeline_stages` — durability lives in
the database, not the scheduler. FastAPI + HTMX + Jinja2 dashboard. Telegram bot
for approvals. Tailscale for remote access. NSSM to run as a Windows service.
`keyring` for secrets. Video from Higgsfield's official Python SDK
(`pip install higgsfield-client`). Images from Seedream 4.5 and Nano Banana Pro.
Scraping via nodriver, in a separate worker process.

Do not add a message broker, a workflow engine, a vector database, or a frontend
framework. Every one of those was considered and rejected in the Brief; if you
think one is now necessary, argue it explicitly before adding it.

## Invariants — these are not suggestions

1. IDEMPOTENT PUBLISHING. Every content item gets a UUID at creation. The
   publish tool checks `publications` for `(content_id, channel)` before calling
   any platform API, and this check lives in a `PreToolUse` hook, not in a
   prompt. Use the outbox pattern: intent-to-publish is written in the same
   transaction as approval. Double-posting must be structurally impossible.

2. AI DISCLOSURE IS ALWAYS SET. Every published item sets the platform's
   AI-disclosure flag and carries C2PA metadata embedded at generation time.
   Non-disclosure is the only documented distribution penalty in this space
   (Brief §A1). Never build logic that hides or minimizes AI use.

3. NO AUTOMATED OUTBOUND ENGAGEMENT. Replies to comments on our own posts are
   fine. Automated liking, following, or comment-spraying is an explicit,
   enforced platform violation. Do not build it, even if asked later.

4. NOTHING IS SCORED BEFORE ITS MATURATION WINDOW. 10 days TikTok, 3 days
   Instagram. Any judgment earlier is provisional and may trigger triage, never
   a strategy change.

5. NO STRATEGY CHANGE BELOW THE EVIDENCE THRESHOLD. ~20–30 observations of the
   relevant attribute, computed from that attribute's own variance. A single bad
   post never triggers a rewrite. Every stored learning is a posterior with a
   credible interval, never a point claim.

6. AGENTS DO NOT GRADE THEMSELVES. Growth & Analytics scores every post and
   every agent. An agent's self-assessment never triggers a change; measured
   external KPIs do. Reflection explains why, after the data already said what.

7. `config/invariants.yaml` IS READ-ONLY TO AGENTS. It holds brand voice, legal
   constraints, KPI formula structure, evidence thresholds, the exploration
   floor and the spend cap. Enforce this in tool permissions, not by asking
   nicely. If an agent can edit it, the governance model is decorative.

8. SPEND IS CAPPED IN CODE. Every LLM call and generation call writes to
   `cost_ledger` tagged by asset and agent role. A guard function checks the
   rolling sum before launching any stage and refuses to proceed past the cap.
   Set `max_budget_usd` per query and cap subagent depth and concurrency via
   `CLAUDE_CODE_MAX_SUBAGENT_SPAWN_DEPTH` and
   `CLAUDE_CODE_MAX_CONCURRENT_SUBAGENTS`.

9. UNATTENDED MEANS `dontAsk`. Never `default` permission mode — a headless
   agent will stall forever waiting for a callback nobody answers. Never
   `bypassPermissions` for anything with external side effects. Publish, spend
   and delete tools are hook-gated, not allowlisted.

10. EVERY STRATEGY CONTAINS FALSIFIABLE HYPOTHESES. A strategy with no
    disconfirmable, KPI-tied, time-bounded claim is rejected by the schema, not
    by review. This is the structural defense against generating plausible
    strategy prose forever.

11. EXPLORATION FLOOR IS A CALENDAR QUOTA. 15–25% of weekly posts use attribute
    combinations the model is not confident about. Allocate it as explicit
    slots, not as sampling-algorithm discretion that can be quietly starved.

12. STRUCTURED OUTPUT EVERYWHERE. Pydantic models, JSON Schema draft-07. Agents
    return validated objects, never prose the orchestrator has to parse.

## Agent roster (Brief §B1)

Standing, as programmatic `AgentDefinition` entries in versioned Python — not
loose markdown files: CMO, Social Media Manager, Copywriter, Art Director,
Video Producer, Growth & Analytics, Community Manager.

Ephemeral research scouts, spawned per cycle and discarded: competitor scout,
pattern scout, trend/velocity scout, own-performance analyst.

Model assignment: Sonnet 5 for CMO, SMM, Copywriter, Growth. Haiku 4.5 for Art
Director, Video Producer, and all classification/tagging/moderation. Opus 5 only
for quarterly strategy resets. Structure every prompt with static content first
and variable content last so caching actually helps.

**SUPERSEDED 2026-09-11** — the operator reassigned every agent tier: Fable 5 for the CMO and the quarterly reset, Opus 5 for SMM and Growth, Opus 4.6 for the other five agents. Haiku 4.5 still holds classification/tagging/moderation and the QA gates. Current table: CLAUDE.md §Stack; the assignment itself lives in `agents/roster.py`, which now owns the model strings.

Restrict tools per agent at the definition level. The Art Director never gets
the publish tool. The Community Manager gets reply tools and nothing outbound.

## Cost discipline while you build

Stages 3–5 run several times a week per channel. Implement them as deterministic
workflows that call specialists as bounded functions — not as open-ended agent
deliberation per post. Multi-agent deliberation is for stages 1–2, which run
weekly and monthly. Getting this wrong makes cost scale with post volume.

## What to ask me about

Ask before: adding a paid service not in the Brief; changing the phase order;
choosing anything the Brief marked as needing live verification (Higgsfield
credit costs per model, exact platform metric names); or if a platform API turns
out to work differently than §A1 describes — that section is verified but these
APIs change.

Do not ask before: writing tests, refactoring, adding logging, or choosing
library-level details within the decided stack.

## Start here

Phase 0. Set up the repository structure from Brief §B6, the schema from §B5,
the state machine, the scheduler, the cost ledger, the Telegram bot, and the
NSSM service wrapper. The milestone is a pipeline that runs on schedule,
survives a reboot mid-run, and pages me when something fails.

Write a `CLAUDE.md` at the repo root first, summarizing the invariants above and
pointing at this Brief, so future sessions in this repo inherit them.

============================ END PROMPT ============================
```

---

## Two things to do before you paste this

**1. Fill in at least one asset** using the schema in §B8, especially the competitor list. The system will build fine without it, but the first real cycle needs it, and the competitor list is the highest-leverage input in the whole system.

**2. Start the TikTok audit today.** It's the only item with a multi-week external dependency, and everything else can proceed in parallel while it sits in a queue.

---

## Open questions I'd still like answered

- **How many assets, and what are they?** Verticals, audiences, goals. The `zarzillagames` address suggests games are involved — is that all of them, or one of several?
- **Which accounts already exist**, with roughly what following, and are they Business or Creator accounts yet?
- **Do you have a Higgsfield subscription already**, and at which tier? The Plus tier appears to be the floor for your video volume.
- **Desktop-only or the hybrid VPS split?** §B4 makes the case for the split; it's a $6–12/month decision.
- **Do you have a domain and a public site?** The TikTok audit requires one with a linked Privacy Policy and Terms of Service.

---

## Sources

**Platform primary**
[Instagram Content Publishing](https://developers.facebook.com/docs/instagram-platform/content-publishing/) ·
[Instagram API with Instagram Login](https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/) ·
[Instagram Insights](https://developers.facebook.com/docs/instagram-platform/insights/) ·
[Facebook Reels Publishing](https://developers.facebook.com/docs/video-api/guides/reels-publishing/) ·
[Page Stories API](https://developers.facebook.com/docs/page-stories-api/) ·
[Graph API Rate Limiting](https://developers.facebook.com/docs/graph-api/overview/rate-limiting/) ·
[Long-Lived Access Tokens](https://developers.facebook.com/docs/facebook-login/guides/access-tokens/get-long-lived/) ·
[TikTok Content Posting API](https://developers.tiktok.com/doc/content-posting-api-get-started) ·
[TikTok Content Sharing Guidelines](https://developers.tiktok.com/doc/content-sharing-guidelines) ·
[TikTok App Review Guidelines](https://developers.tiktok.com/doc/app-review-guidelines) ·
[TikTok Research API FAQ](https://developers.tiktok.com/doc/research-api-faq) ·
[TikTok Recommendation System](https://www.tiktok.com/transparency/en/recommendation-system) ·
[How TikTok Recommends Videos](https://newsroom.tiktok.com/en-us/how-tiktok-recommends-videos-for-you)

**Large-sample studies**
[Metricool 2026 Social Media Study](https://metricool.com/social-media-study/) ·
[Metricool TikTok 2026 (2.3M posts)](https://metricool.com/press-release-tiktok-study-2026/) ·
[Metricool Instagram 2026 (24.3M posts)](https://metricool.com/press-release-instagram-study-2026/) ·
[Buffer posting frequency (2.1M posts)](https://buffer.com/resources/how-often-to-post-on-instagram/) ·
[Socialinsider Facebook benchmarks (25M posts)](https://www.socialinsider.io/social-media-benchmarks/facebook) ·
[Socialinsider TikTok video length (6M videos)](https://www.socialinsider.io/blog/how-long-are-tiktok-videos/) ·
[Nowadays Media engagement by follower tier](https://nowadays.media/blog/influencer-engagement-rate-benchmarks-2026-by-platform-niche-follower-tier/) ·
[Hootsuite engagement rate formulas](https://blog.hootsuite.com/calculate-engagement-rate/)

**Generation stack**
[Higgsfield API docs](https://docs.higgsfield.ai/docs) ·
[Higgsfield Python SDK](https://github.com/higgsfield-ai/higgsfield-client) ·
[Higgsfield commercial rights](https://higgsfield.ai/creator-hub/help-center/account/who-owns-my-generations-and-can-i-use-them-commercially) ·
[Nano Banana Pro pricing](https://www.aifreeapi.com/en/posts/nano-banana-pro-pricing) ·
[Seedream 4.5](https://openrouter.ai/bytedance-seed/seedream-4.5) ·
[Recraft API](https://www.recraft.ai/blog/discover-the-power-of-recrafts-image-generation-api) ·
[Suno commercial terms](https://terms.law/ai-output-rights/suno/) ·
[TikTok Commercial Music Library limits](https://usethirdchair.com/blog/tiktok-commercial-library-what-brands-can-really-use) ·
[Instagram business accounts and music copyright](https://sriplaw.com/blog/instagram-business-accounts-and-copyright/) ·
[Vercel Satori](https://github.com/vercel/satori) ·
[Remotion Captions](https://www.remotion.dev/docs/captions/api)

**Research and scraping**
[Anti-detect browser benchmark 2026](https://ianlpaterson.com/blog/anti-detect-browser-benchmark-patchright-nodriver-curl-cffi/) ·
[Scrapfly — scraping TikTok](https://scrapfly.io/blog/posts/how-to-scrape-tiktok-python-json) ·
[Scrapfly — scraping Instagram](https://scrapfly.io/blog/posts/how-to-scrape-instagram) ·
[LLM web scraping cost analysis](https://webscraping.ai/blog/llm-web-scraping) ·
[Meta v. Bright Data ruling](https://www.lowenstein.com/news-insights/publications/client-alerts/meta-v-bright-data-ruling-has-important-implications-for-webscraping-activities-by-investment-advisers-im) ·
[hiQ v. LinkedIn](https://calawyers.org/privacy-law/ninth-circuit-holds-data-scraping-is-legal-in-hiq-v-linkedin/) ·
[Meta Content Library eligibility](https://transparency.meta.com/researchtools/meta-content-library/) ·
[Viral pattern analysis methodology](https://www.shortimize.com/blog/how-to-find-viral-video-patterns-in-your-niche) ·
[Trend velocity detection](https://later.com/blog/how-to-spot-a-trend-before-it-peaks/) ·
[pytrends is dead](https://dev.to/esteban_ortega/pytrends-is-dead-heres-how-to-get-google-trends-data-in-2026-1a18)

**Agents, optimization, and failure modes**
[Building Effective Agents](https://www.anthropic.com/engineering/building-effective-agents) ·
[Multi-Agent Research System](https://www.anthropic.com/engineering/multi-agent-research-system) ·
[Agent SDK subagents](https://code.claude.com/docs/en/agent-sdk/subagents) ·
[Agent SDK permissions](https://code.claude.com/docs/en/agent-sdk/permissions) ·
[Agent SDK structured outputs](https://code.claude.com/docs/en/agent-sdk/structured-outputs) ·
[Claude pricing](https://platform.claude.com/docs/en/about-claude/pricing) ·
[GEPA: Reflective Prompt Evolution](https://arxiv.org/abs/2507.19457) ·
[Reflexion](https://arxiv.org/abs/2303.11366) ·
[When Can LLMs Actually Correct Their Own Mistakes?](https://direct.mit.edu/tacl/article/doi/10.1162/tacl_a_00713/125177/When-Can-LLMs-Actually-Correct-Their-Own-Mistakes) ·
[When "Better" Prompts Hurt](https://arxiv.org/html/2601.22025v1) ·
[Why Do Multi-Agent LLM Systems Fail?](https://arxiv.org/abs/2503.13657) ·
[Clickbait vs. Quality (WWW 2024)](https://arxiv.org/abs/2401.09804) ·
[Agents that Matter: Removal-Based Attribution](https://arxiv.org/html/2605.27621) ·
[HiPlan: Hierarchical Planning for LLM Agents](https://arxiv.org/html/2508.19076) ·
[LLM strategic advice produces "trendslop" (HBR)](https://hbr.org/2026/03/researchers-asked-llms-for-strategic-advice-they-got-trendslop-in-return) ·
[Algorithmic confounding and homogenization](https://dl.acm.org/doi/10.1145/3240323.3240370)

**Policy and platform changes**
[Instagram AI Creator labels](https://www.netinfluencer.com/instagram-launches-ai-creator-labels-to-flag-accounts-that-regularly-use-ai-generated-content/) ·
[Instagram December 2025 originality update](https://www.mediapost.com/publications/article/414773/instagram-algorithm-update-discourages-reposted-co.html) ·
[Cross-platform AI labeling requirements](https://www.auditsocials.com/blog/cross-platform-ai-content-labeling-requirements-2026-meta-google-tiktok-youtube-comparison) ·
[TikTok fake engagement policy](https://www.auditsocials.com/blog/tiktok-fake-artificial-engagement-policy-2026-bots-bought-followers-account-risk) ·
[Meta App Review timelines](https://bundle.social/blog/meta-app-review-20-days)
