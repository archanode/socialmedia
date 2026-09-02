# Competitor set extension — Gin Rummy Super

Researched 2026-09-02. Extends the `competitors` block in `config/assets/ginrummysuper.yaml`.
Method: every handle below was verified against a PRIMARY source — the publisher's own game
website, or the social link the publisher wrote into its own App Store / Google Play description.
Search-result snippets and third-party summaries never count as verification here; where they are
the only evidence, the handle is listed as a CANDIDATE with the field effectively blank and the
places checked recorded. Follower counts are tagged `[M]` unless read from the publisher's own page.

India note: Indian rummy titles are included as REFERENCE ONLY — India is a hard-excluded market
for this brand (Meta prohibited list + PROG Act; see `jurisdictions` in the asset file). They must
never enter outlier scoring as targets.

---

## 1. Verified handles

### Instagram (game-specific, verified)

| Handle | Product (publisher) | Tier | Primary source |
|---|---|---|---|
| `@solitaire_grand_harvest` | Solitaire Grand Harvest (Supertreat / Playtika) | adjacent | solitairegrandharvest.com footer, read 2026-09-02 |
| `@phase10_worldtour` | Phase 10: World Tour (Mattel163) | adjacent — "rummy inspired card game" is the publisher's own description | phase10.mattel163.com, read 2026-09-02 |
| `@theoriginalrummikub` | Rummikub (official app, Kinkajoo / Rummikub brand) | adjacent | rummikub.com, read 2026-09-02. Caveat: BRAND-level account covering the physical tile game and the apps together — score with care, not like-for-like against a single-title app account |

### Instagram (company-level only — context, never like-for-like)

| Handle | Company | Card titles | Primary source |
|---|---|---|---|
| `@beach_bum_fun` | Beach Bum Ltd | Gin Rummy Stars, Spades Royale, Rummy Rush | bbumgames.com (home AND the Spades Royale game page link only these), 2026-09-02 |
| `@aviagamesofficial` | AviaGames | Solitaire Clash | aviagames.com, 2026-09-02 |
| `@lite_games` | LITE Games GmbH | Canasta, Rummy, Solitaire | lite.games, 2026-09-02 |

### Facebook (game-specific, verified)

| Page | Product (publisher) | Tier | Primary source |
|---|---|---|---|
| `facebook.com/solitairegrandharvest` | Solitaire Grand Harvest (Playtika) | adjacent | solitairegrandharvest.com footer — the site itself says "2.6 Million community members", 2026-09-02 |
| `facebook.com/spadesroyale` | Spades Royale (Beach Bum) | adjacent | Publisher's OWN App Store description (id1253406625): "Like us on Facebook for FREE COIN OFFERS! https://www.facebook.com/spadesroyale/", read 2026-09-02 |
| `facebook.com/spadesplus` | Spades Plus (Zynga) | adjacent | zynga.com/games/spades-plus game page, game-specific links section, 2026-09-02 |
| `facebook.com/Phase10Official` | Phase 10: World Tour (Mattel163) | adjacent | phase10.mattel163.com, 2026-09-02 |
| `facebook.com/TheOriginalRummikub` | Rummikub (brand) | adjacent | rummikub.com, 2026-09-02. Same brand-level caveat as the IG account |
| `facebook.com/canastajunction` | Canasta Junction (Canasta Junction, LLC) | adjacent — "the #1 Modern Canasta App", demographic bullseye for the 45+ female cohort | canastajunction.com, 2026-09-02 |

### Twitter/X (verified, lower priority — recorded because primary sources listed them)

| Handle | Product | Primary source |
|---|---|---|
| `@Samthedog_tw` | Solitaire Grand Harvest (mascot account) | solitairegrandharvest.com, 2026-09-02 |
| `@spadesplus` | Spades Plus (Zynga) | zynga.com game page, 2026-09-02 |
| `@RummikubApps` | Rummikub apps | rummikub.com, 2026-09-02 |

### YouTube (verified)

| Channel | Product | Primary source |
|---|---|---|
| `youtube.com/@canastajunction` | Canasta Junction | canastajunction.com, 2026-09-02 |
| `youtube.com/channel/UCO_XO4j-H0vdjHfUkd__8BQ` | Phase 10: World Tour | phase10.mattel163.com, 2026-09-02 |
| `youtube.com/channel/UC5VVq-kaSux_2uDJBXIvckA` | Rummikub | rummikub.com, 2026-09-02 |

### TikTok

**Zero.** Not one competitor checked — direct, adjacent, or regional — links a TikTok account from
any primary source. See pattern §3.

---

## 2. Products whose handles could NOT be verified (and where I looked)

Recorded so nobody re-checks blindly, per the asset file's own convention.

- **Grand Gin Rummy / Grand Gin Rummy 2 (GameDuell GmbH)** — tier: DIRECT, the most important
  unresolved one. Looked: grandginrummy.com (HTTP 403 to automated fetch, twice, including
  subpages); Grand Gin Rummy 2 App Store description id1390476599 (no social links at all); the
  original game's Google Play listing `com.gameduell.gin.rummy.card.game` (404 — apparently
  delisted, superseded by GGR2). CANDIDATE from search results only: `facebook.com/grandginrummy`
  — a page by that name exists, but nothing publisher-controlled that I could reach links it.
  Handle field stays blank. A human with a browser can settle this in one visit to
  grandginrummy.com's footer. No Instagram surfaced anywhere, which if confirmed is another
  direct-rival-without-IG instance.
- **Tiki Solitaire TriPeaks (Scopely)** — tier: adjacent, large. Looked: solitairetripeaks.com
  (official blog — no social links); play.solitairetripeaks.com (web shop — no social links).
  CANDIDATE from search only: `facebook.com/solitairetripeaks`, "1M+ likes" `[M]`. Not linked from
  any Scopely-controlled page I could reach.
- **Microsoft Solitaire Collection (Microsoft Casual Games)** — tier: adjacent, demographic fit
  strong. Looked: microsoftcasualgames.com (JS-only shell, empty to fetch). CANDIDATE from search
  only: `facebook.com/microsoftsolitaire` (describes itself as the official fan page; ~108K likes
  `[M]`).
- **Trickster Cards (Trickster Cards, Inc.)** — tier: adjacent (Hearts, Spades, Euchre, Pinochle,
  Bridge — nine trick-taking games, older-skewing web/mobile audience). Looked: trickstercards.com
  — NO social links on their own site at all. Recorded as a positive absence: this competitor
  appears to invest in product and web search, not social. Do not score against it.
- **Canasta Palace (Spiele-Palast GmbH)** — tier: adjacent. Looked: canasta-palace.com — no social
  links on the site. Recorded absence.
- **Solitaire Clash (AviaGames)** — tier: adjacent (direct rival to Solitaire Cash, already in the
  file). Looked: aviagames.com — company-level socials only (§1). No game-specific handle found on
  a primary source.
- **Rummy Rush (Beach Bum)** — tier: adjacent (rummy, same publisher as Gin Rummy Stars). Looked:
  bbumgames.com game page (links only company socials) and App Store description id1613159053 (no
  social links). Notable: Beach Bum gave Gin Rummy Stars its own IG but not this title.
- **Pogo (Electronic Arts)** — tier: adjacent platform (classic card/board games, older audience).
  Looked: pogo.com — JS-only shell, empty to automated fetch. Nothing verified either way.
- **UNO! Mobile (Mattel163)** — not pursued: weaker niche fit (broader/younger than the 45+ card
  cohort). mattel163.com links no socials; uno.mattel163.com redirects to their store.

### Regional — Indian rummy (REFERENCE ONLY, hard-excluded market)

The Indian rummy market is large and social-native, but none of the three biggest operators links
socials from pages I could reach:

- **RummyCircle (Games24x7)** — rummycircle.com landing: no social links (app-download page).
- **Junglee Rummy (Junglee Games)** — jungleerummy.com: HTTP 403 to automated fetch.
- **A23 Rummy (Head Digital Works)** — a23.com: download links and a contact email only.

If anyone later wants these for reference-scoring of content formats, verify in a browser. They
must never be scored as targets: India is on Meta's prohibited list and the asset file hard-excludes
it regardless of how the 2025 Act reads.

---

## 3. Pattern observed: where this niche actually invests

**The existing finding strengthens, with a sharper boundary.** The file's current claim — direct
rivals run Facebook and not game-specific Instagram — held for every new pure-card-niche title from
a small or mid-size publisher:

| Product | FB (game-specific) | IG (game-specific) | TikTok |
|---|---|---|---|
| Spades Royale (Beach Bum) | YES — advertised in their own App Store copy | no | no |
| Spades Plus (Zynga) | YES | no | no |
| Canasta Junction | YES | no | no |
| Rummy Rush (Beach Bum) | no game socials at all | no | no |
| Grand Gin Rummy (GameDuell) | candidate only, unverified | none found anywhere | no |
| Trickster Cards | none — no social investment found | no | no |

And the counter-instances are all BIG-BRAND or big-UA-budget titles:

| Product | IG (game-specific) | Who's behind it |
|---|---|---|
| Phase 10: World Tour | YES | Mattel |
| Skip-Bo (already in file) | YES | Mattel |
| Solitaire Grand Harvest | YES | Playtika |
| Solitaire Cash (already in file) | YES | Papaya (heavy UA spend) |
| Rummikub | YES (brand-level) | 70-year-old physical brand |
| Gin Rummy Stars (already in file) | YES | Beach Bum — their one exception, not their norm |

**Refined hypothesis (REQ-011 framing — a hypothesis, not a fact):** game-specific Instagram in
this niche is a big-brand/big-budget behavior, not a niche norm. Publishers whose entire business
is 45+ card players — Zynga's card studio, Beach Bum's other titles, Canasta Junction, Trickster —
put their public social investment into Facebook or into nothing. This now agrees with the audience
research and the owned-audience ratio (35K FB vs 1,885 IG) from a fourth direction.

**New sub-finding — TikTok is empty.** Across ~15 products checked, not a single primary source
linked a TikTok account. Zero, including the big brands that do run Instagram. For the pending
TikTok channel decision (`platform_gates.tiktok`, Zernio route): there is no competitor cohort to
score against on TikTok at all. Any TikTok outlier scoring would have to borrow from outside the
niche, and time-to-traction there has no niche baseline.

**Scoring-hygiene note for Stage 1:** the verified Instagram additions are all ADJACENT tier
(solitaire, Phase 10, Rummikub, spades). The direct gin-rummy IG cohort is still exactly one
account (`@ginrummystars`). Outlier scoring on Instagram is therefore scoring against adjacent
big-budget titles — expect their baselines to run hot relative to what a gin-rummy title can do,
and keep tier labels attached to every observation so the posterior doesn't inherit the mismatch.

---

## 4. Follower counts seen (tagged)

- Solitaire Grand Harvest FB: "2.6 Million community members" — publisher's own website, 2026-09-02.
- Tiki Solitaire TriPeaks FB: 1M+ likes `[M]` — search snippet, page itself unverified as official.
- Microsoft Solitaire Collection FB: ~107.8K likes `[M]` — search snippet, unverified as official.
- Rummy Rush: 1.5M downloads `[M]` (third-party) — a download count, not a follower count; recorded
  only to size the title.

No other counts were visible from primary sources through automated fetch; Facebook and Instagram
pages themselves are not fetchable from this environment, so counts for the newly verified pages
should be read off the pages by a human at merge time.
