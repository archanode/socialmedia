# E4 Chess Trainer: competitive set and audience research

Researched 2026-10-16. Method: raw HTML of each publisher's own pages fetched with curl and grepped
for social links (more reliable than rendered summaries; a rendered fetch of chesskid.com missed a
Facebook link that is present in the raw HTML). A handle is VERIFIED only where the publisher's own
domain links it; the `seen_on` URL is that page. Everything else is UNVERIFIED or `null`.

Tags: [V] read directly off the publisher's own page on 2026-10-16. [M] secondary or observed.
No [E] sources were found for this topic. [F] items were excluded (see notes).

Bonus, not a competitor: e4chess.training itself links `instagram.com/e4chesstraining/` and
`facebook.com/profile.php?id=61595537482001` [V, seen on https://e4chess.training]. No TikTok or
YouTube link appears on the site.

```yaml
competitors:
  - name: ChessKid (by Chess.com)
    url: https://www.chesskid.com
    positioning: "\"The #1 Chess Platform for Kids\"; title tag \"Chess Online For Kids - 100% Safe and Free\"; safety pitch: no chat, auto-generated usernames, child activity reports [V]"
    audience: Children, sold to parents and schools. The site claims "10 million+ kids" in its meta description [V, the publisher's own claim, not a measured figure]
    pricing: "Free plus a 'Gold Member' tier ('Unlimited everything!'). No price shown on the homepage or /membership HTML [V: price not stated]"
    handles:
      instagram: {handle: null, status: UNVERIFIED, seen_on: "not linked on chesskid.com. A 2019 ChessKid blog post refers to 'our Instagram' without naming a handle: https://www.chess.com/blog/ChessKid/chesskid-coms-incredible-2019"}
      facebook:  {handle: chesskidcom, status: VERIFIED, seen_on: https://www.chesskid.com}
      tiktok:    {handle: null, status: UNVERIFIED, seen_on: "not linked on chesskid.com and not found by search"}
      youtube:   {handle: "@ChessKidOfficial", status: VERIFIED, seen_on: https://www.chesskid.com}
    formats_observed:
      - "[M] YouTube: challenge videos built around a creator or a kid ('Can A 10-Year-Old Girl Beat FunMasterMike...'), trap and gambit listicles ('6 Opening Traps For Kids'), 'mistake to avoid' tips, kid-game moments ('Who ACTUALLY Played This Move In A ChessKid Game??'), Shorts. Clickbait-energy titles with !?! punctuation"
      - "[M] Tone is loud and playful, aimed at the child rather than the parent. That is the opposite register from E4's calm one"

  - name: Chess.com (incl. Dr. Wolf coach bot and Lessons)
    url: https://www.chess.com
    positioning: "\"Play chess online for free... over 250 million members\" [V, publisher's own claim]. Dr. Wolf is now a coach bot inside Chess.com's computer-play roster ('Practice with coach bots...') rather than a standalone product [V, https://www.chess.com/play/computer/dr-wolf]"
    audience: Everyone. Mass market, from beginners to titled players
    pricing: "Freemium with paid tiers (one tier named 'Diamond' is visible). Prices are rendered client-side and could not be read from /membership [V: not readable]"
    handles:
      instagram: {handle: wwwchesscom, status: VERIFIED, seen_on: https://www.chess.com}
      facebook:  {handle: chess, status: VERIFIED, seen_on: https://www.chess.com}
      tiktok:    {handle: "@chess", status: VERIFIED, seen_on: https://www.chess.com}
      youtube:   {handle: "user/wwwChesscom", status: VERIFIED, seen_on: https://www.chess.com}
    formats_observed:
      - "[M] Not inspected this session (Instagram and TikTok are not readable without a logged-in browser). Do not assume formats"

  - name: Chessable (by Chess.com)
    url: https://www.chessable.com
    positioning: "\"Never Forget Your Openings\"; 'science-backed learning techniques to help boost your retention by up to 95%' [V that this is the publisher's claim; the 95% figure is the publisher's own and unverified, so do not repeat it as fact]"
    audience: Improving and club players studying openings and repertoires; adult-skewed
    pricing: "Free signup; PRO membership 'for one low monthly rate', no amount on the homepage [V: price not stated]. Individual courses are sold separately [M]"
    handles:
      instagram: {handle: chessable, status: VERIFIED, seen_on: https://www.chessable.com/blog/about/}
      facebook:  {handle: chessable, status: VERIFIED, seen_on: https://www.chessable.com/blog/about/}
      tiktok:    {handle: null, status: UNVERIFIED, seen_on: "not linked on chessable.com or its blog"}
      youtube:   {handle: "channel/UCxVGiP4dl19wwGJlCy3_u8g (channel title 'Chessable')", status: VERIFIED, seen_on: https://www.chessable.com/blog/about/}
    formats_observed:
      - "[M] YouTube: GM interviews and quote-titled clips ('Gawain Jones: \"It's useless to follow the computer's top line\"'), live move-by-move explanations by GMs"
      - "[M] Note that this quote is itself anti-engine-line messaging, so 'explain, don't show the engine line' is not unique to E4"

  - name: Lichess
    url: https://lichess.org
    positioning: "'a free/libre, open-source chess server powered by volunteers and donations'; '100% free'; sells no ads or user data, 'and never will' [V, https://lichess.org/about]"
    audience: Everyone; strong with adults who object to ads and paywalls
    pricing: "Free. Optional Patron donations [V]"
    handles:
      instagram: {handle: lichessdotorg, status: VERIFIED, seen_on: https://lichess.org/about}
      facebook:  {handle: lichessdotorg, status: VERIFIED, seen_on: https://lichess.org/about}
      tiktok:    {handle: "@lichessdotorg", status: VERIFIED, seen_on: https://lichess.org/about}
      youtube:   {handle: "@LichessDotOrg", status: VERIFIED, seen_on: https://lichess.org/about}
    formats_observed:
      - "[M] YouTube: event coverage and player interviews (Olympiad 2026 round clips). Not a beginner-teaching channel"
      - "[M] No parent dashboard or child-specific controls, according to a third-party comparison site (https://chessiverse.com/compare/best-chess-platform-for-kids). That site is a commercial competitor, so verify before citing"

  - name: Noctie
    url: https://noctie.ai
    positioning: "\"A chess bot that's built for your training\" / \"a training partner at your level\" [V]"
    audience: Adult improvers who want human-like practice opponents and feedback
    pricing: "Monthly €14/mo; Yearly €96 (€8/mo); 7-day free trial on both [V, noctie.ai]. This is the closest price point to E4's €9.99 to €19.99 range"
    handles:
      instagram: {handle: null, status: UNVERIFIED, seen_on: "not linked on noctie.ai; not found by search"}
      facebook:  {handle: null, status: UNVERIFIED, seen_on: "not linked on noctie.ai"}
      tiktok:    {handle: null, status: UNVERIFIED, seen_on: "not linked on noctie.ai; not found by search"}
      youtube:   {handle: "@noctieai (channel title 'Noctie Chess')", status: VERIFIED, seen_on: https://noctie.ai}
    other: "X @noctieai and a Discord are linked [V]. noctie.ai also links youtube.com/@HangingPawns, which appears to be a partner creator rather than a Noctie-owned channel [M]"
    formats_observed:
      - "[M] YouTube: IM-presented instructional videos ('The Dream Rook Endgame • IM Emil Stefanov')"

  - name: Aimchess
    url: https://aimchess.com
    positioning: "\"Learn Chess Your Way\"; 'helps chess players like you improve faster' through analytics on your own games plus personalised lessons; also sold to coaches [V]"
    audience: Rating-focused adult improvers and coaches
    pricing: "Standard free; Premium $7.99/mo; annual $57.99 ($4.85/mo) [V, aimchess.com]"
    handles:
      instagram: {handle: aimchess_digital_coach, status: VERIFIED, seen_on: https://aimchess.com}
      facebook:  {handle: theaimchess, status: VERIFIED, seen_on: https://aimchess.com}
      tiktok:    {handle: null, status: UNVERIFIED, seen_on: "not linked on aimchess.com"}
      youtube:   {handle: "channel/UC9rqyNvI4hZ0qYyP1rk7r0w (title 'Aimchess.com')", status: VERIFIED, seen_on: https://aimchess.com}
    formats_observed:
      - "[M] YouTube: product explainers and feature guides ('Aimchess: The Cure For Chess', 'Opening Trainer Guide')"

  - name: Story Time Chess
    url: https://storytimechess.com
    positioning: "\"WE TEACH KIDS CHESS!\"; 'Where stories come alive and chess becomes an adventure—watch your child grow smarter, braver, and more confident' [V]"
    audience: Parents of young children (testimonials mention ages around 3). Online and in-home classes (NYC, LA, Bay Area), camps, school licensing, a board game via PlayMonster, franchising [V]
    pricing: "No prices on the homepage [V: not stated]"
    handles:
      instagram: {handle: storytimechessofficial, status: VERIFIED, seen_on: https://storytimechess.com}
      facebook:  {handle: StoryTimeChessOfficial, status: VERIFIED, seen_on: https://storytimechess.com}
      tiktok:    {handle: "@storytimechess", status: VERIFIED, seen_on: https://storytimechess.com}
      youtube:   {handle: null, status: UNVERIFIED, seen_on: "not linked on storytimechess.com"}
    formats_observed:
      - "[M] Not inspected (Instagram and TikTok are not readable without a browser). The site leads with parent outcome language ('smarter, braver, more confident'), which is the closest copy register to E4's parent-facing posts"

  - name: Chessly (GothamChess / Levy Rozman)
    url: https://www.chessly.com
    positioning: "\"The Internet's Chess Teacher\"; 'Perfect for new and improving players'; 7-day money-back guarantee [V]"
    audience: Beginner-to-intermediate adults, many of whom arrive through GothamChess YouTube
    pricing: "Membership plans exist; no amounts on the homepage [V: not stated]"
    handles:
      instagram: {handle: null, status: UNVERIFIED, seen_on: "not linked on chessly.com. Third-party bios list @gothamchess (Levy's personal account, not Chessly's)"}
      facebook:  {handle: null, status: UNVERIFIED, seen_on: "not linked on chessly.com"}
      tiktok:    {handle: null, status: UNVERIFIED, seen_on: "not linked. Third-party sites list @levyrozman (personal), unconfirmed"}
      youtube:   {handle: "channel/UCQHX6ViZmPsWiYSFAyS0a3Q (channel title 'GothamChess')", status: VERIFIED, seen_on: https://www.chessly.com}
    formats_observed:
      - "[M] Distribution is creator-led: the brand's social presence is the founder's personal channel, not a brand account"
```

```yaml
audience_pain_points:
  - pain: "Rating/Elo anxiety: avoiding online or rated games for fear of losing points; 'don't tell me to just play casual'"
    tag: "[M]"
    source: https://www.chess.com/forum/view/for-beginners/lowering-elo-loss-anxiety
  - pain: "The fear is really the feeling losing gives you, not the number"
    tag: "[M]"
    source: https://lichess.org/@/TheOnoZone/blog/chess-enlightenment/y5qpgJdX
  - pain: "Analysis labels a move 'inaccuracy/mistake/blunder' but never says WHY; engine lines are unreadable for beginners"
    tag: "[M]"
    source: https://chess.com/forum/view/for-beginners/analysis-tells-me-a-move-is-excellent-good-inaccurate-or-a-blunder-but-why
  - pain: "Feeling overwhelmed by too many resources and courses; not knowing where to start; GM videos 'go way over my head'"
    tag: "[M]"
    source: https://www.chess.com/forum/view/general/newbies-where-to-start
  - pain: "Returning adult player feels overwhelmed and frustrated"
    tag: "[M]"
    source: https://chess.com/forum/view/general/returning-to-chess-after-10-years-feel-overwhelmed-and-frustrated
  - pain: "'Am I too old / a slow learner?': adult starters doubting they can improve"
    tag: "[M]"
    sources:
      - https://chess.com/forum/view/general/is-35-too-late-to-start-playing-chess
      - https://www.chess.com/forum/view/for-beginners/your-opinion-is-requested-am-i-a-slow-learner?lc=1
  - pain: "Plateau: adults avoid experimenting because short-term rating losses hurt, so they stay stuck"
    tag: "[M]"
    source: https://lichess.org/forum/redirect/post/BZjQkNER
  - pain: "Parents: child melts down or cries after losing; 'it's just a game' does not help"
    tag: "[M]"
    sources:
      - https://community.autism.org.uk/f/parents-and-carers/23222/why-is-losing-a-game-a-big-deal/198752
      - https://chesswizards.com/buzz/helping-your-child-handle-a-chess-loss
  - pain: "Parents: worry about chat with strangers and age restrictions on general chess sites"
    tag: "[M]"
    sources:
      - https://chess.com/forum/view/general/age-restrictions-should-be-enforced-by-chess-com
      - https://theconversation.com/3-things-to-consider-before-you-let-your-child-play-chess-online-136115
  - pain: "Parents: the child outgrows kid apps ('too basic for older kids'), leaving a gap between ChessKid and adult platforms"
    tag: "[M] (commercial comparison site, which is itself a competitor)"
    source: https://chessiverse.com/compare/best-chess-platform-for-kids
```

## Notes

- **Where E4 sits** [M, my synthesis]: the field splits into kid-safe but loud (ChessKid, Story
  Time Chess), adult-improver but engine- or rating-centric (Aimchess, Noctie, Chessable), and
  mass-market or free (Chess.com, Lichess). Among the brands checked, nobody leads with "calm, no
  ratings, plain-language explanations" for both parents and adults. The "explain why, not the
  engine line" message does appear, though: Chessable has a GM clip titled "It's useless to follow
  the computer's top line", and the third-party eval+ extension exists. Treat it as a strong angle,
  not an unoccupied one.
- **Safety baseline is set by ChessKid** [V]: no chat, auto usernames, activity reports. E4's
  parent controls (quiet hours, weekly report, no leaderboards, guardian consent) need to clear that
  bar in posts, not just match it.
- **Price anchors** [V]: Aimchess $7.99/mo ($57.99/yr), Noctie €14/mo (€96/yr). E4 Advanced at
  €9.99 sits between them, and Pro at €19.99 is above both. Chess.com, ChessKid, Chessable and Chessly
  prices could not be read from static HTML and are left unstated rather than recalled from memory.
- **Not observed**: Instagram and TikTok post formats for every brand. Those pages need a logged-in
  browser, and the chrome-devtools MCP failed to connect this session. Format notes come only from
  YouTube channel pages. No follower or engagement figures are recorded anywhere in this file.
- **Excluded or not researched**: Play Magnus / Magnus Trainer, which has been folded into
  Chess.com since the 2022 acquisition [M, from memory, not checked]; Chess King; Dr. Wolf as a
  standalone app (now a Chess.com coach bot).
- **[F] excluded**: generic "chess makes kids smarter / raises IQ" claims that appear in competitor
  and blog marketing. Not evaluated here and not to be used in copy. Also excluded: Chessable's
  "boost retention by up to 95%" as a factual claim (kept above only as a quote of the publisher's
  own claim). No hook percentages or growth case studies were collected.
- No Reddit thread surfaced directly through search. The pain points come from the Chess.com and
  Lichess forums plus parent communities, so phrasing sampled from r/chessbeginners and r/chess
  would strengthen the set.
