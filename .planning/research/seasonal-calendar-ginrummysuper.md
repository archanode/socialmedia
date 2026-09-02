# Gin Rummy Super — proposed year-round seasonal calendar (Feb–Sep fill)

Compiled 2026-09-02. Proposal only — nothing here is merged into
`config/assets/ginrummysuper.yaml` until the operator reviews.

**Why this exists.** The approved creative library's observed rhythm is entirely
Q4: Halloween → Black Friday → Cyber Monday → Christmas → New Year
(`seasonal_calendar_observed` in the asset record). Nothing was found for
February through September. The next proven beat from today is Halloween,
~8 weeks out. This document proposes the Feb–Sep fill.

**Evidence discipline, applied to a marketing calendar.** Per CLAUDE.md:
- Dates of fixed civic/retail holidays are checkable facts — tagged `[V]`.
- "National X Day" registry dates have no primary source (they are invented by
  registries and blogs) — tagged `[M]`, verify before scheduling creative spend.
- **Every "this occasion will resonate with this cohort" claim below is a
  hypothesis, not a fact** (REQ-011). The audience-fit rationale says why the
  hypothesis is worth testing; the maturation windows and evidence thresholds
  (REQ-004/005) decide whether it survives. No occasion here earns permanent
  calendar status until its own posts have scored.
- Occasions proposed here are natural candidates for REQ-012 exploration slots:
  they are exactly the "attribute combinations the model is not confident about".

**Ground rules carried in from the asset record (hard, not preferences):**
- Audience: US-primary, 45+, core 45–70, female-skewed. No teen-coded moments,
  no trending-audio beats. (`audience`, `age_rating.creative_rule`)
- 18+ only: no under-18 talent, imagery, or styling — anywhere, ever.
- Never imply gambling. `blocked_terms_social`: casino, slots, jackpot, wager,
  bet, betting, stake, odds, payout, "the house" — **substring-matched today**,
  so innocent words containing them trip the filter (see §5).
- No luck/fortune framing (the existing `Black_friday_fortune` and
  `Santas_lucky_Puzzle` assets already violate this — flagged in the yaml).
- No cognitive/health claims, no "real players" claims beyond the approved
  phrase, no politics/religion/alcohol, no false scarcity.
- India hard-excluded; avoid India-centric occasions (no Holi, Diwali, or
  India-rooted rummy culture beats — note that "rummy" content SEO-adjacent to
  Indian real-money rummy apps is a discoverability hazard, §6).

Pillar targets for reference: play_smarter 0.30 · whats_on 0.25 ·
collections 0.20 · community 0.15 · card_culture 0.10.

---

## 1. Shape of the year (the strategic read)

The Q4 cluster is a **retail/promo** rhythm (deals, events, urgency). Feb–Sep
for this cohort should NOT copy that shape — running deal-frenzy beats
year-round both exhausts the audience and leans on the urgency framing the
compliance block distrusts. The proposed fill has a different texture:

- **Four anchor beats** with genuine cohort gravity: Valentine's Day,
  Mother's Day, July 4th, Grandparents Day.
- **Four seasonal-texture beats** that serve collections/card_culture:
  first day of spring, summer solstice, Christmas in July, Labor Day.
- **One brand-owned tentpole** in the deadest stretch (August) that we control
  and can move: Porch League August.
- Everything else is engagement filler, used sparingly.

play_smarter (the biggest pillar, 30%) is deliberately almost absent below:
strategy content is evergreen and should not be forced into seasonal clothes.
The calendar fills `whats_on`/`collections`/`community`/`card_culture` weeks;
play_smarter runs on its own cadence underneath.

---

## 2. Proposed calendar, February → September

Dates give the general window plus the next occurrence from today (Sep 2026
beats land this month; Feb–Aug beats next land in 2027).

### FEBRUARY

**Valentine's Day — ANCHOR**
- Window: Feb 7–14 (Feb 14, 2027 is a Sunday). `[V]` date.
- Audience fit: the strongest non-Q4 retail moment for 45–70 US women; hearts
  are literally a suit. Long-married cohort responds to warm, unsaccharine
  takes better than romance-heavy ones — "the couple that plays cards" angle.
- Pillar: collections (hearts-themed deck reveal) + community (prompt: "Who
  taught you to play — and who do you still play with?").
- Concept: "Queen of Hearts" deck reveal; a post on gin rummy as a
  two-player game — "made for two" framing.
- Compliance: clean. Avoid "sweetheart deal"-style promo copy (deal-frenzy
  texture) and any "love is a gamble" wordplay (gambling framing).

**Presidents' Day** — SKIP. No cohort or card relevance; pure filler, and
mattress-sale energy. Listed so nobody re-proposes it.

### MARCH

**First Day of Spring — TEXTURE**
- Window: Mar 19–21 (equinox Mar 20, 2027). `[V]` date.
- Audience fit: seasonal-refresh content indexes well with this cohort on
  Facebook; zero cultural baggage; a natural deck/theme moment.
- Pillar: collections (spring deck / pastel table themes) + whats_on if a
  spring in-game event exists.
- Concept: "Spring refresh at the card table" — new deck art reveal, garden
  imagery.
- Compliance: clean. This is also the compliant landing spot for spring
  energy that might otherwise drift toward Easter (see §4).

### APRIL

April is intentionally quiet — its obvious occasions all fail compliance
(April Fools, Easter, Tax Day — all in §4). Proposed use of the month:

**"Cards on the Table" heritage week — brand-owned, card_culture**
- Window: any fixed week in April, brand's choice; no external date to chase.
- Audience fit: the card_culture pillar (gin rummy history, card-table
  nostalgia) is pure reach content for a cohort that actually played gin
  rummy at kitchen tables. April has no competing tentpole, so the low-promo
  pillar gets a clear week.
- Pillar: card_culture + community.
- Concept: mini-series — where gin rummy came from (invented in New York,
  c. 1909), why it beat whist at the kitchen table, "what your family called
  the rules". Ends with a community prompt on house rules… **which must not
  be phrased "house rules" — substring "the house" risk if written "the house
  rules"; say "family rules" or "table rules"** (§5).
- Compliance: clean if drafted carefully. Do not drift into skill-vs-chance
  history (the yaml explicitly bans litigating that framing), and do not
  romanticise smoky gambling parlours — kitchen tables, not card rooms.

### MAY

**Mother's Day — ANCHOR (strongest proposal in this document)**
- Window: week before second Sunday of May (May 9, 2027). `[V]` date.
- Audience fit: the core demo IS the honoree. Most brands market Mother's Day
  *at* gift-buyers; almost nobody speaks to the mothers themselves. A
  female-skewed 45–70 audience being celebrated directly, in an unhurried
  voice, is the single best audience-fit moment outside Q4.
- Pillar: community (primary) + collections (a "for the queens" deck nod).
- Concept: "This one's for you" — celebrate the player herself; prompt:
  "What's your victory ritual when you go gin?" No gift-guide framing, no
  "treat mom" (she's the reader, not the recipient's buyer).
- Compliance: clean, with one trap: **no under-18 imagery** even though
  motherhood invites family scenes — adult players only, per the 18+ creative
  rule. And never "even grandma can play" energy (voice rule).

**Memorial Day — TEXTURE, light touch**
- Window: last Monday of May (May 31, 2027). `[V]` date.
- Audience fit: the cohort observes it; summer-kickoff framing (porch season,
  long weekends) fits the unhurried voice.
- Pillar: community / card_culture ("long weekend, long games").
- Compliance: keep it summer-kickoff, not patriotic-solemn — a card game
  brand doing remembrance content reads badly; a card game brand doing
  "screen door open, cards out" reads fine. Low-key single post, not a beat.

### JUNE

**Summer Solstice / Porch Season Opener — TEXTURE**
- Window: Jun 20–21 (Jun 21, 2027). `[V]` date.
- Audience fit: "longest evening of the year" maps directly onto the
  card-table nostalgia this cohort actually lived — porch and lake-house
  games. Strong visual territory for generation (golden hour, porch, cards).
- Pillar: card_culture + collections (summer deck).
- Concept: "The longest evening of the year deserves the longest game" —
  porch-golden-hour key art, summer deck reveal.
- Compliance: clean. (Father's Day, Jun 20, 2027, collides with the solstice
  window in 2027 — see filler list §3; solstice wins the slot, Father's Day
  gets at most a same-week community post.)

### JULY

**Independence Day — ANCHOR**
- Window: Jul 1–4. `[V]` date.
- Audience fit: the biggest secular family-gathering holiday of the US
  summer; cookout-and-cards is a real memory for this cohort, and the
  audience is US-primary so the beat excludes no one we serve. (For the
  CA/UK/AU secondary audience it's just summer content — acceptable.)
- Pillar: community + collections (Americana deck).
- Concept: "Cards at the cookout" — who's the family champion? Leaderboard/
  tournament tie-in if a July in-game event exists.
- Compliance: patriotic-decorative is fine; keep clear of anything
  flag-political (topics_off_limits: politics). No "declare independence
  from boredom" copy — hype register violates voice.

**Christmas in July — WHATS_ON BRIDGE (the clever one)**
- Window: Jul 25 ±3 days. `[M]` — retail convention, no official date.
- Audience fit: this cohort knows the trope from QVC/Hallmark, which aimed it
  at exactly this demographic. And strategically: it lets the brand reuse its
  ONLY proven creative register (the Q4 holiday promo rhythm) in the deadest
  retail stretch — as reference/style input for newly generated art per D-50,
  never republished bytes.
- Pillar: whats_on (a mid-summer Holiday Event in-game would complete it) +
  collections.
- Concept: "Christmas in July at the card table" — snow-globe-in-summer deck,
  or a July holiday event echoing the December one.
- Compliance: MODERATE FLAG. The proven Q4 assets it echoes are exactly the
  ones the yaml flags for luck/fortune framing (`Santas_lucky_Puzzle`). The
  echo must copy the festive texture, NOT the luck framing — and per the
  media_origin_policy caution, do not hand the flagged Q4 assets to the
  generator as style reference without stripping that framing risk. Also:
  Christmas imagery is culturally-religious-lite; secular imagery only
  (snow, gifts, cocoa — no nativity), same logic as the Easter rejection §4.

### AUGUST (deadest month — owned tentpole)

**Porch League August — BRAND-OWNED TENTPOLE**
- Window: all of August, weekly rhythm. No external date; we own it.
- Audience fit: August has no compliant external occasion with cohort gravity
  (the candidates all fail — §3/§4). Rather than forcing filler, run an owned
  month-long community beat: a named casual "league" — weekly themes,
  leaderboard shoutouts, a finale week. Owned beats can also be moved and
  A/B-tested in future years, which external holidays can't.
- Pillar: community (primary) + whats_on (weekly cadence) + play_smarter
  (one tip per week fits naturally here — the only seasonal slot proposed
  for the biggest pillar).
- Concept: "Porch League" — four weekly community rounds through August,
  winners get a leaderboard spotlight (spotlight = recognition only; anything
  that smells like a prize of value violates `must_never_imply`).
- Compliance: clean IF the recognition-not-prizes line holds, and the name
  avoids every substring trap ("Porch League" is clean; "Summer Stakes" or
  any "-stakes" name is not, §5).

### SEPTEMBER

**Labor Day — TEXTURE**
- Window: first Monday of September (Sep 7, 2026 — five days from today;
  then Sep 6, 2027). `[V]` date.
- Audience fit: last long weekend of summer; "one more porch weekend"
  texture… **written exactly NOT as "one more" — `one more hand` is a banned
  gambling-harm trope string. Say "the last long weekend of summer."** (§5)
- Pillar: community / card_culture.
- Concept: "Summer's last long weekend — deal yourself in." Closes the
  Porch League arc if August ran it.
- Compliance: clean with the phrasing caution above.

**National Grandparents Day — ANCHOR, WITH A HARD CONSTRAINT**
- Window: first Sunday after Labor Day (Sep 13, 2026; Sep 12, 2027). `[V]`
  (US presidential proclamation, 1978 — a real observance, not a registry
  invention).
- Audience fit: a large fraction of the 45–70 female core are grandmothers;
  cards-across-generations is one of the truest stories this brand can tell.
- Pillar: community + card_culture.
- Concept: "The rules you inherited" — celebrate the tradition-keepers;
  prompt: "Who dealt you your first hand?" (Past-tense, adult-memory framing.)
- Compliance: **REAL TENSION, manageable.** The natural imagery —
  grandparent teaching grandchild — is BANNED: no under-18 talent or imagery,
  ever, for an 18+ simulated-gambling-rated title. The beat survives only in
  adult-side framing: adults remembering being taught, adults playing with
  adult children, the empty chair at the card table filled online. Any
  generated image for this beat must contain adults only — put that in the
  generation prompt explicitly, because "grandparents day" as a naive image
  prompt WILL produce children. Also: never "even grandma" condescension
  (voice rule). If the CMO can't hold this line, cut the beat — it is the
  proposal most likely to fail in generation, not in copy.

---

## 3. Filler-tier occasions (genuinely usable, never anchors)

| Occasion | Date | Verdict |
|---|---|---|
| National Card Playing Day | Dec 28 `[M]` (registry) | Q4, outside our gap — but note it exists; the Q4 plan should claim it. |
| Father's Day | 3rd Sun Jun (Jun 20, 2027) `[V]` | Usable single community post ("who taught you?"). Audience is female-skewed so it's secondary; collides with solstice window in 2027. |
| National Best Friends Day | Jun 8 `[M]` | Decent fit — gin rummy is a two-player social game; "invite a friend" post. Registry day: zero external gravity, works only as a light excuse. |
| National Dog Day | Aug 26 `[M]` | Honest engagement bait — "cards on the table, dog on the lap" UGC prompt. Flagging per the task brief: this is generic national-day filler that is nonetheless genuinely strong for Facebook engagement with this cohort. One post, inside Porch League August. |
| National Relaxation Day | Aug 15 `[M]` | On-voice (unhurried) but weightless. Backup only. |

---

## 4. REJECTED occasions — and why (as load-bearing as the accepted list)

**Rejected on gambling adjacency (the non-negotiable class):**
- **Super Bowl Sunday (early Feb).** The largest US betting event of the year.
  Any card-game brand content in that slipstream reads as gambling-adjacent;
  squares pools and prop-bet culture are the ambient context. Also violates
  `blocked_terms_social` at the copy level almost unavoidably ("odds",
  "bet"). REJECT.
- **March Madness (mid-Mar–early Apr).** Bracket culture IS betting culture;
  "bracket" content from an 18+ simulated-gambling-rated title volunteers the
  exact framing `casino_word_policy` exists to avoid. Also a trademark
  minefield. REJECT.
- **Kentucky Derby (first Sat May).** A wagering event, full stop. REJECT.
- **Anything "sweepstakes"-shaped.** Off-limits by topic (`topics_off_limits`
  line 1) AND the word itself contains blocked substring `stake`. REJECT.

**Rejected on luck/fortune framing:**
- **St. Patrick's Day (Mar 17).** The occasion's entire iconography — luck of
  the Irish, four-leaf clovers, pots of gold — IS the banned luck/fortune
  framing, plus a gold-coins visual that reads slot-adjacent, plus strong
  drinking-culture coding (alcohol off-limits). A stripped "wear green" deck
  post is possible in theory, but the residue after stripping luck + gold +
  drink is nothing worth posting. REJECT — and note the temptation will
  recur because it's the only marquee moment in March; first-day-of-spring
  is the compliant March slot instead.

**Rejected on topics_off_limits (religion/politics/health/alcohol):**
- **Easter (Mar 28, 2027).** Religious holiday; `topics_off_limits` bans
  religion outright. A fully secular egg-hunt event (the in-game Royale Hunt
  even rhymes with it) is arguably possible, but the yaml gives no
  religious-vs-secular carve-out and this document won't invent one. REJECT
  at proposal level; if the operator wants a spring event, hang it on the
  equinox instead — same weeks, zero religious surface. (Operator may
  overrule with an explicit carve-out; that's their call, not the CMO's.)
- **International Women's Day (Mar 8).** Best demographic match on the whole
  calendar — and unusable: IWD content is read as activism, and
  politics/activism is off-limits. A depoliticised version would be worse
  than none. REJECT.
- **Juneteenth (Jun 19).** Not this brand's story to tell; brand
  participation reads as politics under `topics_off_limits`. REJECT.
- **Cinco de Mayo (May 5).** Drinking-holiday coding in the US (alcohol
  off-limits) plus cultural-appropriation exposure. REJECT.
- **Oktoberfest (late Sep).** Alcohol, definitionally. REJECT.
- **American Heart Month (Feb).** "Hearts" pun is tempting for a card brand;
  it's a HEALTH observance — health claims and wellness framing are
  off-limits (the Lumosity trap's neighborhood). REJECT.

**Rejected on audience/voice:**
- **April Fools (Apr 1).** Voice anti-adjective "ironic"; prank content from
  an app this cohort trusts with purchases erodes exactly the trust it runs
  on. REJECT.
- **Tax Day (Apr 15).** Financial-stress framing sits next to the banned
  "depictions of financial pressure" gambling-harm trope; nothing playful
  survives contact. REJECT.
- **National Senior Citizens Day (Aug 21).** Correct demographic, fatal
  framing: the voice rule bans talking down about age, and a card game
  labelling its own players "senior citizens" is that mistake performed
  publicly. Grandparents Day carries the intergenerational story without the
  label. REJECT.
- **Back-to-school (Aug–Sep).** Targets households with school-age children
  and is teen/child-coded — collides with the 18+ creative rule from both
  directions. The tempting "empty nest — quiet afternoons again" reframe for
  our cohort ALSO fails, on a different rule: the natural copy ("the house is
  quiet again") contains blocked substring **"the house"** (§5). REJECT.
- **Galentine's Day (Feb 13).** Right gender-skew, wrong generation — a
  millennial-native, sitcom-born trope; using it is trend-chasing in exactly
  the way the brief says not to. The Valentine's beat already carries a
  friendship angle without the borrowed name. REJECT.
- **National Solitaire Day (May 22 `[M]`).** A competitor's flagship category
  (Solitaire Cash). Celebrating it markets the adjacent genre. REJECT.

---

## 5. Substring-filter traps in seasonal copy (the filter is dumb; the calendar must not be)

`blocked_terms_social` is case-insensitive SUBSTRING matching today. These
seasonal-adjacent strings trip it despite being innocent — flagged per the
task brief; the QA gate should expect them:

| Innocent copy | Trips on | Seasonal context it will appear in |
|---|---|---|
| "better", "get better at gin" | `bet` | play_smarter copy year-round |
| "mistake" | `stake` | play_smarter ("common mistakes") |
| "sweepstakes" | `stake` | any giveaway-shaped idea (also banned by topic) |
| "the house is quiet", "the house rules" | `the house` | empty-nest angle; April heritage week prompt |
| "time slots", "tournament slots" | `slots` | whats_on event scheduling copy |
| "odds and ends" | `odds` | casual listicle copy |
| "alphabet", "Tibet", "Elizabeth" | `bet` | rare, but names/captions can contain it |
| "one more hand" | gambling_harm_tropes term (exact) | Labor Day / any "season's ending" copy — see §2 September |
| "high stakes", any "-stakes" event name | `stake` | never name an event this |

Two standing consequences:
1. **No proposed occasion NAME above trips the filter** — checked. "Porch
   League", "Cards on the Table", "Christmas in July" are all clean.
2. The `never_say` yaml already treats convert/redeem/exchange hits as
   REVIEW-not-reject; `bet`/`stake`/`slots`-substring false positives above
   deserve the same lane eventually, but until the filter grows word
   boundaries, seasonal copy should simply route around these strings.

**Bonus trap, unique to this brand: "gin" is also a drink.** Alcohol is
off-limits, and the pun ("gin o'clock", "gin and tonic weather", martini-glass
imagery) will occur to every copywriter every summer. Ban the drink pun
explicitly in the CMO prompt; the word "gin" alone is obviously fine.

---

## 6. Open items for the operator / CMO

1. **Confirm the Feb–Sep absence is real.** The yaml itself says the Q4-only
   read rests on 7 named files of 309 images; a full pass over the Miro
   [UI] General Posts + Holidays frames should confirm no spring/summer
   creative exists before this calendar is treated as filling a true gap.
2. **In-game event alignment.** whats_on beats (Christmas in July, Porch
   League) are 10× stronger with a matching in-game event. Does the LiveOps
   calendar have Feb–Sep events today? OWNER_INPUT_REQUIRED.
3. **Brand anniversary.** The app has existed since ~2019 (store id
   1485220209). A launch-anniversary beat is a free owned tentpole if the
   date is known. OWNER_INPUT_REQUIRED.
4. **Easter carve-out.** §4 rejects Easter on the letter of
   `topics_off_limits: religion`. If the operator intends secular-retail
   holidays to be exempt (as the existing Christmas creative implies they
   are), say so in the yaml — the same ruling then covers Christmas in July.
5. **India-adjacent rummy SEO.** card_culture content about "rummy" history
   will algorithmically neighbor Indian real-money rummy content (a huge
   category). Not a blocker for US-targeted organic, but keep "gin rummy"
   as the full term in copy and hashtags, never bare "#rummy".

## 7. Summary table

| Month | Beat | Tier | Pillar(s) | Risk |
|---|---|---|---|---|
| Feb | Valentine's Day | Anchor | collections, community | clean |
| Mar | First Day of Spring | Texture | collections, whats_on | clean |
| Apr | Cards on the Table heritage week (owned) | Owned | card_culture, community | phrasing traps |
| May | Mother's Day | Anchor | community, collections | no minors in imagery |
| May | Memorial Day | Texture | community | keep light, not solemn |
| Jun | Summer Solstice | Texture | card_culture, collections | clean |
| Jul | July 4th | Anchor | community, collections | avoid politics edge |
| Jul | Christmas in July | Bridge | whats_on, collections | luck-framing echo; secular only |
| Aug | Porch League (owned) | Owned tentpole | community, whats_on, play_smarter | recognition, never prizes |
| Sep | Labor Day | Texture | community | "one more hand" trope trap |
| Sep | Grandparents Day | Anchor | community, card_culture | adults-only imagery, hard |

Rejected outright: Super Bowl, March Madness, Kentucky Derby, St. Patrick's,
Easter, IWD, Juneteenth, Cinco de Mayo, April Fools, Tax Day, Senior Citizens
Day, back-to-school, Galentine's, Solitaire Day, Oktoberfest, Heart Month,
anything sweepstakes-shaped.
