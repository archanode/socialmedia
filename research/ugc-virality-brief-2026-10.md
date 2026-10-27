# UGC short-video virality — evidence brief behind `guides/_shared/ugc-video.md`

Compiled 26 October 2026 from a web research pass (≈60 sources, listed at the end). This file
is where the NUMBERS live. The playbook carries none, by this project's evidence rule.

## How to read the tags

The research pass used its own legend; mapped to CLAUDE.md's scheme:

| Research tag | Meaning | CLAUDE.md tag | What the system may do with it |
|---|---|---|---|
| [P] | Platform-published (TikTok, Meta, Kantar×TikTok, Mosseri) — primary but self-interested | **[V]** for platform *rules* (what is allowed, how labels work); **[M]** for platform *performance claims* | Rules → hard-coded. Performance claims → prior with CI and n. |
| [M-r] | Measured dataset with a stated sample (Benly, Vidmob, Motion/Runneth, Collabstr) | **[E]** when methodology is disclosed; **[M]** when the vendor sells the thing measured | Prior the learning loop tests. Never a fact. |
| [V-r] | Vendor / agency claim, no sample | **[M]** at best; **[F]** where contradicted or circular | Hypothesis only; [F] items are excluded from prompts entirely. |
| [A] | Anecdote / case study | **[M]** | Illustration, never a rule. |
| [L] | Law, regulator ruling, platform policy text | **[V]** | Hard rule. |

**Folklore the research surfaced and the playbook deliberately excludes [F]:** "85% watch
sound-off" (traces to an old Verizon/Publicis survey, re-quoted ever since); "70% decide in 3
seconds" and every "N% in M seconds" figure (CLAUDE.md already bans these); "captions = 80%
more completion" (single vendor blog, no sample); "post at 7pm" timing rules; "sends is the
#1 signal" ranked as a fact.

---

## 1. Hook rate and the first three seconds

**Benchmarks** — Benly, 12,347 ads / 842 accounts, Jan–Mar 2026 [E]. Hook rate = 3-second
plays ÷ impressions.

| | Median | Top 10% | Bottom 25% |
|---|---|---|---|
| Meta (all) | 28% | 45% | 18% |
| Meta Reels | 31% | | |
| TikTok | 33% | 55% | 21% |
| YouTube Shorts | 29% | | |

- Gaming category adjustment in the same set: +22% hook rate, +20% CTR, attributed to
  gameplay footage. [E]
- UGC vs polished, same set: hook 34% vs 26% on Meta (+31%), 41% vs 29% on TikTok (+41%);
  CTR +33% Meta, +44% TikTok; **brand recall −29% for UGC**. [E] — this is why the playbook
  insists on the end card + one organic logo cut-in.
- Practitioner thresholds (Runneth/Motion) [M]: <25% hook = creative problem; 25–35%
  decent; >35% strong. Hold rate (15s plays ÷ 3s plays): 40–50% average, >60% strong.
- Agniverse, 5,800+ organic creator videos to Oct 2026 [M — agency-run]: organic UGC hook
  rate 70–80% vs paid 30–45%; only 1–3% of videos become outliers (>100K views); in one
  instrumented campaign **8 of 34 hooks produced >85% of views**; view-to-install 0.5–2%
  blended, talking-head 1–2%, slideshow 0.2–0.4%.
- Billo H1 2026 [M]: Toys & Games had the best hook rate of 14 categories; cross-industry
  CTR 1.93%.

**What hooks, measured**
- Vidmob × TikTok, 1,678 ads / 7.3B impressions [E]: everyday people out-hook celebrity
  talent 1.7×; celebrity −13% 6s-VTR; direct-to-camera talking head +14% 2s-VTR and 1.5×
  hooking power; creator believed to actually use the product 1.5× more likely to hook;
  **logo-only opener −14% 6s-VTR**; product shot alone +17%.
- Benly Entertainment & Media Q1 2026, 4,039 Meta video creatives [E]: hook-type share —
  Visual Intrigue 36%, Bold Statement 32%, Pattern Interrupt 21%, **Question 4%**. Bold
  Statement and Pattern Interrupt hooks live 31 days avg vs 23 for Visual Intrigue; in a
  separate 523-ad survivor set, question hooks were 8% of 30+ day survivors.
- Meta × Toluna, ~100 ads × ~100 viewers, 4 countries [M]: brand + core message within 5s →
  1.7× more likely to drive strong purchase intent; native-feeling elements (emoji,
  direct-to-camera, lower-fi) beat polished.
- TikTok creative guidance [V as rule]: proposition in first 3s, hook within 6s, 5–10
  words/sec of on-screen text, 3–5 creatives per ad group.
- Royal Match audit, 65 ads [M]: top openers are an immediate threat to the character;
  easy-success-then-hard-fail narrative; packshot + "Play Now" essential; **UGC/live-actor
  formats appeared only among LOW performers for this IP.**
- Color Block Jam (17.5M downloads / $23M in 3 months) [A]: unsolved-level hook, native
  click/snap audio instead of music, "no ads" in first 3s.

## 2. Retention structure

- **Length** — Benly [E]: TikTok CTR peaks at 6–15s. Shortimize summary of a 35B-view Shorts
  analysis [M, unnamed]: peaks ≈13s and at a full 60s; 30–45s underperforms. Reels: 2024
  studies favour 15–30s, 2025 studies 60–90s for average engagement [M, unnamed]. Mosseri's
  stated Reels requirements [V]: ≤3 min, hook, captions, audio, no watermark. Opus [M]:
  retention 60–80% at 7–15s, 40–60% at 15–30s, rarely >30% past 45s. Paid install ads:
  15–30s is the pragmatic range.
- **Pacing** [M]: a cut or visual change every 1.5–3s; static shots >4s are the danger zone;
  text elements 1–2s each. Hook window is the first 1.5s, before the caption overlay appears.
- **Loop endings**: rewatches count toward watch time (Hootsuite/Mosseri [V]); no published
  A/B on loop lift — practice-based [M].
- **Captions**: Mosseri lists captions as a prerequisite for recommendation [V]. Sound-off
  percentages are [F].
- **Safe zones (1080×1920)** [M — figures conflict across guides; verify in Ads Manager]:
  TikTok keep key content in central 80–90%, avoid bottom ≈20% (≈384px) and right-edge icons;
  Reels/FB Reels top 14% (≈269px), bottom 35% (≈672px), sides 6% (≈65px); Stories top
  10–15%, subtitles ≈10–12% from bottom.

## 3. Sound

- Kantar × TikTok [P→M]: 88% say sound is essential; 73% would "stop and look" at ads with
  audio. Meta/Toluna [M]: audio+visual beats visual-only. Captions still mandatory because
  Reels/Shorts default to muted autoplay.
- Native gameplay sound / ASMR: Color Block Jam top ads used real click/swipe sounds [A];
  Coin Master social ads open on "oddly satisfying" coin animations [A]; Apptopia tracked 13
  consecutive quarters of ASMR-game growth [M].
- Talking-head direct-to-camera is the single most-measured hook lift (Vidmob +14% 2s-VTR)
  [E]. Lo-fi VO and green-screen react are practitioner conventions [M]; **no controlled data
  comparing VO styles.**
- Spark Ads vs standard in-feed (TikTok-reported) [P→M]: +134% completion, +157% 6s
  view-through, +142% engagement, 9.7% vs 5% CVR lift.
- **Licensing [L→V]**: TikTok's General library is personal-use; Business accounts and any
  paid ad must use the Commercial Music Library (~1M tracks) or licensed/original audio; CML
  tracks carry per-placement limits, Premium tracks may carry fees; CML use is in-TikTok only
  — the same creative on Meta/Google needs separate rights. Trending General-library sound on
  a business post is a takedown risk; Sony sued DSW in 2025 over social ads. Instagram
  Business accounts get a restricted royalty-free library; licensed tracks can be muted
  post-hoc. Workaround used by apps: Spark Ads on a creator's organic post, or original VO +
  native SFX.
- Instagram trending-audio tooling [V]: trending arrow beside audio; Professional Dashboard →
  Trending audio (US pro accounts); music picker Trending tab.

## 4. CTA

- Benly CTA guide [M, no sample stated]: specific CTAs beat generic by 42%; first-person
  ("Start My Free Game") ~25% better; formal CTAs underperform on TikTok by 20–30%; visual CTA
  elements +33% CTR over text-only; primary CTA in the last 20% of the video; for 15–30s, soft
  overlay ≈50% + hard CTA at 80–100%; minimum 5,000 views per placement variant.
- Royal Match audit [M]: ads without packshot/CTA over-represented among losers.
- "Free offer" intent rose from 21% to 36% of entertainment creatives Jan→Mar 2026 (Benly)
  [E] — "it's free" is the live objection-killer.
- Routing [V]: organic Reels caption links are not clickable (Meta Verified exception);
  comment-to-DM automation (ManyChat/Inrō) is safe only via Meta's official API, triggered by
  the viewer's own action; unsolicited DM links are the risky pattern; **no conversion data
  published by vendors** [M]. Trial Reels cannot be boosted or run as ads (Kapwing) — the
  pipeline is organic test → winner → Spark/Partnership ad.

## 5. Formats and scenarios — what has evidence

- Everyday-person talking head (Vidmob [E]); Spark/creator-handle distribution (TikTok [M]);
  rivalry/revenge storylines (Monopoly GO creators — #monopolygo videos at 100Ks–millions of
  views while #coinmaster rarely >100K, Liquid & Grit [A]); "how much time/money I spent"
  confessionals (Monopoly GO [A] — time is usable, money is not for this roster); "no ads /
  offline" feature praise (Royal Match, Color Block Jam [A]); unsolved-level open loops [A];
  celebrity/mascot IP (Playtika, Coin Master — expensive, measured weaker on hook than
  everyday people [E]).
- Bounty (UK parenting app) via #mumtok Spark Ads [A, agency]: 67× installs, −75% CPI, one
  creator video 27M views, no scripts, creators at all follower tiers.
- **Couples / "wife vs husband": no measured data found — trend lists and freelancer supply
  only [M→hypothesis].**
- **"This app pays me" [L]**: TINA.org Ad Alert 21 Oct 2025 on Solitaire Clash — creator
  posts claiming spending money while fine print says non-withdrawable Bonus Cash; missing
  disclosures; class action alleging bots and chance-based play. Solitaire Cash/Smash
  creators retracting earnings claims ($1,300 → $0.30) in The Post, Apr 2026. Banned in the
  playbook for every asset.

## 6. Casting

- Creators 45+ vs <45 (Billo marketplace, vendor data, no n) [M]: hook +6%, ThruPlay +14%,
  CTR +19%, Meta auto-allocated spend ≈+20%, ROAS +7%. Creators 45+ more than doubled their
  share of Billo's marketplace 2022→2025; 30–59 became the largest applicant group. "Brief
  them like they're 22" named as the common mistake.
- Meta 2026 creator report [P→M]: 81% rate expert knowledge as important; expertise outranks
  fame; 75% regularly watch creators they don't follow.
- Twirl [M]: Gen X = 28% of TikTok users, ≈5% of influencer spend; women 40+ out-spend
  under-40s; Gen X creators produce ≈75% longer content; pairing a creator with their own
  mother works for cross-generation relatability.
- Vidmob [E]: everyday people > celebrities 1.7×. Playtika/Coin Master still run celebrity
  campaigns at up to $1M/post — awareness, not hook efficiency.
- Collabstr 2025, 10K collabs [E]: creator pool 78% female on TikTok/IG; UGC rate avg $198
  asked / $178 paid; Reels cost more than TikTok videos ($288 vs $217).
- Chess.com: 6.4M active US players June 2026 (+60% YoY); GothamChess's audience moved from
  ≈99% male to >10% female via proof-video and creator education — on YouTube long-form, not
  short UGC (Axios) [A].
- **No evidence that attraction-led casting ("men/women in engaging situations" read as
  sexual) outperforms recognition-led casting for app installs; the measured evidence points
  the other way (relatability, expertise, same-age faces), and the 18+ social-casino regime
  GRS sits in makes body-led framing a policy risk.** The playbook therefore defines
  men/women on screen as rivals, partners and family.

## 7. Case studies and the misleading-ad line

- **Duolingo** [A]: 50K → 16M+ TikTok followers in ≈4 years; in-house team of 3 +
  contractors; ≈1-week turnaround; attribution only via in-app survey; KPI moved from
  impressions to new users.
- **Monopoly GO** [A/P]: 11.5M US iOS downloads in first 25 weeks (≈2× Coin Master's 5.8M);
  est. >$1M/day spend; three ad buckets (IP, wealth/upgrades, social stealing); creator
  content centred on rivalry/revenge.
- **Royal Match** [M]: animated threat-to-character ads dominate; UGC under-performs for
  this IP. **Caveat for us: the UGC lane may lose to the templated-reel lane on an asset.**
- **Color Block Jam** [A]: 17.5M downloads / $23M in 3 months.
- **Bounty #mumtok** [A]: above.
- **Papaya Solitaire Cash** [P]: +64% D7 ROAS via ironSource — network case, not UGC.
- **Fake gameplay [L]**: UK ASA banned Playrix Homescapes/Gardenscapes ads (minigames reached
  by ≈0.03% of users; the "not actual gameplay" disclaimer did not cure it; CAP 3.1/3.9/3.11).
  Advertised gameplay must be reachable early and typical.
- **Disclosure [L]**: FTC Endorsement Guides apply to AI avatars (honest opinion + material
  connection, clear and conspicuous, not buried in hashtags). FTC Fake Reviews Rule effective
  21 Oct 2024: AI-invented reviewers/testimonials banned, up to $51,744 per violation. New
  York GBL §396-b (eff. 9 Jun 2026): conspicuous disclosure of synthetic performers in ads.
  EU AI Act Art. 50 fully applies 2 Aug 2026. Meta "AI info" label (auto via C2PA or manual);
  TikTok AIGC label required for realistic AI people, unlabeled content can be down-ranked or
  removed; branded AI content needs both the AI label and the commercial toggle. **This is
  the basis for the playbook's "a synthetic person may play a scene but never testify" rule.**

## 8. What's trending — October 2026

- AI-UGC at scale: Meta 4M+ advertisers on gen-AI tools; TikTok Symphony on Seedance 2.0 with
  Symphony Agent (June 2026), free avatars, auto-labelled; cost $1–30 per AI video vs
  $150–500 human [M]. The only semi-controlled head-to-head found (a media buyer's $15K test,
  relayed by Segwise) [A]: human UGC won on ROAS, AI won on variants per dollar (30 vs 3);
  best result = AI-discovered hook re-shot by a human.
- Authenticity backlash, measured: consumer enthusiasm for AI content 60% (2023) → 26%
  (2025) (eMarketer) [M]; 45% of consumers positive on AI ads vs 82% of execs who assume they
  are (Sonata/IAB 2026) [M]; DoubleVerify 2026: 42% EMEA / 49% UK negative toward brands using
  low-quality/uncanny AI ads, only 29% object to polished AI [M]. Incidents: SheerLuxe, DJI
  avatar ad (July 2026). Net: AI is fine for hook screening, localisation and scenes; risky
  as the scaled "honest face" of a trust-sensitive product aimed at 45+ women.
- Instagram signals [V as described by Mosseri]: average watch time, likes per reach, sends
  per reach; sends weigh more for non-follower reach; rewatches count. Trial Reels:
  non-followers only, up to 20/day, cannot be boosted; Kapwing's small test saw 2.3× views
  but lower like-rate [A].
- Formats surging [M]: unsolved-level gameplay, native-audio ASMR, "no ads" messaging,
  time-spent confessionals, cross-generation family rivalry, Spark/Partnership ads over
  brand-handle, lo-fi over polished, TikTok "Brand Chem" co-creation framing. UGC campaigns
  +133% YoY while TikTok-only influencer campaigns slid (eMarketer/Collabstr).

## 9. Creative testing cadence — the numbers the learning loop should seed from

- Volume (Segwise framework) [M]: screen 50–200 raw variants per title per week, validate
  15–40, scale 5–15, iterate 20–60 isolating 1–2 variables. GameAnalytics [M]: 1–2 new
  variants/week per top campaign. Realistic floor for a small studio: 8–12 new hooks/week on
  2–3 proven bodies.
- Statistical floor [M]: 50 conversions per creative in 4 days or 100 in 7 (Segwise);
  detecting a 50% IPM delta ≈78 installs/variant, 30% ≈200, 20% ≈430; early kill if control
  would have 30 installs at that impression count and a variant has ≤15 (Unity via Playio).
  Meta creative-level: ≥2,000 impressions, 50–100 clicks, 3-day minimum.
- Win rates and lifespan: only 5–8% of Meta ads become real winners; ≈half never get
  meaningful spend (Motion/Runneth, 550K ads, $1.3B, Sep 2025–Jan 2026) [E]. Entertainment
  creatives: median lifespan 22 days, 33% survive 30 days, 0% survive 90 (Benly, 7.5K) [E].
  Genre lifespans [M]: hyper-casual 2–6 wks, hybrid 4–10, casual/midcore 6–12.
- Metric stack: hook rate (3s/impr) → hold rate (15s/3s or ThruPlay/3s) → CTR → IPM
  (installs per 1,000 impressions; all-games 8.62, Adjust 2025; Android ≈3× iOS per
  Singular) → CPI (global game $0.56 Adjust; $1.24 all-app Singular Q2 2026) → D7 ROAS. Read
  hook/hold at 2K impressions, CTR at 50–100 clicks, IPM at 50–100 installs.
- Note for this system: these are PAID benchmarks. The organic lane is governed by REQ-004/005
  (maturation windows and evidence thresholds computed from observed variance), which already
  out-rank any constant here.

## 10. Honest gaps

- No neutral source publishes game IPM by social platform.
- No controlled data on couples/battle-of-the-sexes formats, loop endings, or VO style.
- The 45+ creator uplift comes from one vendor (Billo) that sells 45+ creators.
- AI-vs-human head-to-heads are anecdotal or vendor-run.
- Duolingo publishes no install attribution.
- Royal Match is the one public case where UGC lost; there is no public case for a card game
  with a 45+ female audience either way — our own loop is the first measurement.

## 11. Audio licensing for an API-published brand account (added 26 Oct 2026)

Second research pass, primary licence pages where reachable. Meta's own pages block
automated fetching, so the Sound Collection terms below are from third-party pages quoting
them — **save a dated copy of the terms when you accept them.**

- **Instagram's in-app library cannot be attached through the API [V].** The IG media
  reference exposes only `audio_name` (renames your original audio, once) and says "music
  tagging is only available for original audio". Audio spec: AAC, ≤48 kHz, 1–2 channels,
  128 kbps. So every sound must be mixed into the file. (`music.yaml` reached the same
  conclusion from Zernio's docs on 2026-10-08.)
- **Meta Sound Collection still exists [M]** — Meta Business Suite → All tools → Sound
  Collection. Free, royalty-free, made for brands; the licence forbids any use "apart from
  Meta's products" — i.e. **Facebook and Instagram only, never TikTok or YouTube**. Downloading and burning in is the intended workflow; nothing addresses API
  upload specifically, but the terms restrict *where* the video goes, not *how*. Ads:
  probably covered (Meta offers the same library inside Ads Manager). Branded-content
  partnerships: unverified.
- **Business accounts using label/trending music get muted or blocked by Rights Manager
  [V-platform]**, possibly after publication; boosting such a Reel forces new audio.
- **SFX libraries:** Mixkit Sound Effects Free License — commercial use, "online ads" named,
  no attribution [V]. Soundly Free (installed on the operator's machine) — sync into
  productions incl. social, no attribution; set its Freesound add-on to CC0 only [V].
  Pixabay SFX — fine to use, but **scripted or bulk downloading is prohibited** (terms §8)
  [V]. Zapsplat/Uppbeat free tiers need a credit on every use and ban automated downloads
  [V]. YouTube Audio Library — treat as YouTube-only [M].
- **Music beyond Meta:** Mixkit (Free License items) is the existing bed [V]. Pixabay Music
  carries real Content-ID risk — some contributors register tracks; avoid shield-icon tracks
  [V]. For one render that goes everywhere including TikTok and paid ads, **Epidemic Sound
  Business or Artlist Business** are the clean paid answers (company licence, channel
  safelisting) [V]; their Creator/Personal tiers do not cover a company.
- **Craft norms, not data [F-as-performance, kept as craft]:** whoosh starting 100–200 ms
  before a cut; a short transient hit on the hook; one pop per key text line, not per word;
  riser → hit → chime into a payoff; music ducked under dialogue by 15–20 dB; a −1 dBTP
  limiter. No platform publishes a Reels loudness target; −14 LUFS is community convention.
- **What the system now does:** a hand-curated Mixkit SFX pack (25 files, downloaded once,
  manifest with source and licence per file — never fetched live); per-brand palettes; no
  casino-coded sounds; Meta Sound Collection tracks accepted in `music.yaml` with
  `platforms: [instagram, facebook]` and given only to brands with no non-Meta channel.

Sources for this section:
- https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media
- https://www.lilachbullock.com/meta-sound-collection/
- https://allsocial.de/?p=49942
- https://cloudcovermusic.com/music-licensing-guide/facebook-sound-collection
- https://mixkit.co/license/
- https://getsoundly.com/assets/Soundly-EULA.pdf
- https://pixabay.com/service/terms/
- https://pixabay.com/service/faq/
- https://www.zapsplat.com/license-type/standard-license/
- https://uppbeat.io/user-agreement
- https://www.epidemicsound.com/how-it-works/which-plan-is-right-for-you/
- https://artlist.io/blog/personal-plan-vs-unlimited-plan/
- https://www.criticallisteninglab.com/en/learn/loudness/social-media

## Sources

- https://benly.ai/learn/ad-creative/ad-creative-benchmarks-2026
- https://benly.ai/benchmarks/entertainment-media
- https://benly.ai/learn/ad-creative/cta-optimization-guide
- https://agniverse.co/ugc-content-benchmarks
- https://runneth.com/blog/key-creative-performance-metrics
- https://runneth.com/creative-strategy-bootcamp/homebase/2026-creative-benchmarks
- https://billo.app/creative-insider/data-insights/
- https://ads.tiktok.com/help/article/creative-best-practices
- https://www.adweek.com/adweek-wire/report-reveals-key-visual-and-creative-ad-strategies-for-hooking-tiktok-audiences/
- https://tolunacorporate.com/what-makes-short-form-video-ads-work-meta-toluna-study/
- https://ads.tiktok.com/business/en-US/blog/kantar-report-how-brands-are-making-noise-and-driving-impact-with-sound-on-tiktok
- https://www.foximusic.com/blog/commercial-music-licensing-tiktok-guide/
- https://buffer.com/resources/trending-instagram-audio/
- https://inbeat.agency/blog/tiktok-spark-ads
- https://blog.hootsuite.com/instagram-algorithm/
- https://www.socialmediatoday.com/news/instagram-shares-algorithm-2025/738034/
- https://www.kapwing.com/resources/instagram-trial-reels-study-what-we-learned-after-a-trial-reel-hit-1-million-views/
- https://www.shortimize.com/blog/video-length-sweet-spots-tiktok-reels-shorts
- https://www.opus.pro/blog/ideal-instagram-reels-length
- https://www.bytecap.io/blog/science-of-silent-viewing-short-form-video-retention
- https://houseofmarketers.com/guide-to-safe-zones-tiktok-facebook-instagram-stories-reels/
- https://www.inro.social/blog/link-in-bio-dead-link-in-dm-comment-to-dm-automation
- https://segwise.ai/blog/best-ad-creative-hooks-puzzle-games.md
- https://segwise.ai/blog/create-ugc-ads-guide.md
- https://segwise.ai/blog/mobile-game-ua-creative-testing
- https://segwise.ai/blog/ai-ugc-vs-human-ugc-meta-ads-roas-2026
- https://segwise.ai/blog/why-boring-ads-beat-polished-ads.md
- https://segwise.ai/blog/color-block-jam-creative-strategy-breakdown.md
- https://blog.playio.co/ipm-benchmarks-mobile-games
- https://www.gameanalytics.com/blog/creative-refresh-cycles-timing
- https://blog.incymo.ai/?p=1297 (Royal Match audit)
- https://blog.liquidandgrit.com/how-to-do-ua-like-monopoly-go-ad-buckets-tiktok-trends-and-lots-of-platforms-3b942831b559
- https://blog.udonis.co/mobile-marketing/mobile-games/coin-master-advertising
- https://www.blog.udonis.co/mobile-marketing/mobile-games/word-game-marketing
- https://www.thedrum.com/news/2025/02/25/duolingo-s-tiktok-mastermind-its-unhinged-social-strategy-and-killing-its-mascot
- https://kurve.co.uk/project/bounty
- https://unity.com/resources/papaya-gaming-solitaire-cash
- https://truthinadvertising.org/articles/solitaire-clash/
- https://www.thepostathens.com/article/2026/04/solitaire-making-money-on-apps-internet-leanne-abel
- https://advertisinglaw.fkks.com/post/102gij0/liar-liar-mobile-game-ads-under-fire-asa-bans-misleading-ads-for-mobile-games
- https://perkinscoie.com/insights/update/ftc-finalizes-rule-banning-fake-reviews-and-testimonials
- https://dynamisllp.com/knowledge/ai-disclosure-in-2026-recent-developments-and-practical-steps-for-brands-and-influencers
- https://www.cinerads.com/blog/ai-ad-disclosure-requirements
- https://www.makeinfluence.com/en/academy/tiktok-symphony-tiktoks-own-ai-ad-creation-suite-and-digital-avatars-explained
- https://trends.vc/synthetic-ugc-ads-ai-actors-managed-agencies-creative-fatigue/
- https://www.beet.tv/2026/03/gen-ai-ads-consumers-more-bearish-than-ad-execs-and-the-gap-is-widening.html
- https://www.advanced-television.com/2026/08/06/study-ai-slop-poses-growing-risk-to-brand-trust/
- https://corq.studio/insights/analysis-in-brief-inside-the-creator-backlash-to-brands-posting-ai-generated-content-and-developing-ai-influencers/
- https://inbeat.agency/blog/ai-ugc-ads-vs-real-ugc
- https://higgsfield.ai/blog/ai-avatars-vs-ugc-creators-2026
- https://www.viralnation.com/blog/influencing-just-got-older-but-not-in-the-way-you-may-think
- https://www.usetwirl.com/post/mum-s-know-best-the-gen-x-strat
- https://collabstr.com/2025-influencer-marketing-report
- https://www.axios.com/2026/07/15/chess-popular-young-gen-z
- https://www.bandt.com.au/tiktok-focused-on-brand-chem-as-it-launches-whats-next-2025-trend-report/
- https://liftoff.ai/?p=35032
- https://apptopia.com/en/insights/asmr-mobile-games-increase-13-consecutive-quarters/
