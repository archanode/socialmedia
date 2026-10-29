# Facebook group share queue: plan

Status: **BUILT 2026-10-29** (migration 039, `publish/share_queue.py`, dashboard `/shares`,
`ops/seed_share_groups.py`, `tests/test_share_queue.py`). Spike 1 resolved; spike 2 (a human checking
each group) is now the dashboard's roster workflow, and no share happens until a group is marked joined.
On 2026-10-29 the operator asked again for full automation via a browser extension or Playwright; declined
for the reasons below (it is Meta's Terms, not only REQ-003), and this near-automatic version built instead.

Originally: Operator 2026-10-28: "all posts will be shared on groups automatically ...
each post share to different groups as to not spam them". After the facts below, the operator chose the
**share queue, operator taps** version, Facebook only (Instagram skipped).

## Why it is a queue and not automation

- `[V]` Meta removed the Groups API and the `publish_to_groups` permission (Graph API v19, January 2024;
  removed from all versions about 2024-04-22). There is no API path into a group. Zernio, the publishing
  bridge (D-29), supports Pages only.
- The only automatic path left is a browser session logged in as the operator or Page. That breaks three
  locked rules: REQ-003 (no automated outbound engagement, "even if asked in a later session"), REQ-013
  (no browser fingerprint on the publishing identity) and D-29 (browser adapter rejected).
- `[V]` Meta's spam policy covers "posting, sharing ... either manually or automatically, at very high
  frequencies", and restricts accounts at lower frequencies "when other indicators of Spam (e.g. posting
  repetitive content)" are present. The penalty ladder restricts "posting in groups" for two to six
  strikes. Source: transparency.meta.com/policies/community-standards/spam/ and
  .../enforcement/taking-action/restricting-accounts/
- `[F]` Any "safe number of groups per post" figure. Meta publishes none. The caps below are
  operator-set governance values, not findings.

So the system does the research, the rotation and the wording, and a human does every share. Nothing in
this feature calls a platform API or drives a browser.

## Pages and groups, as Meta describes it (`[V]`, Help Center snippets; re-check live)

- "Groups can't invite Pages to join. Pages can only request to join groups." Admins may refuse Pages.
- Post approval may be on: a share can wait for an admin, or be declined.
- The share is made AS THE PAGE where the group allows it. A group that allows only personal profiles is
  out of scope: sharing from the operator's own profile ties a personal identity to the brand (Brief §A2).

## What gets built

### 1. The group roster (migration 039, `share_groups`)

One row per (asset, group): name, URL as found, privacy, member count AS SEEN (with the date), the
group's promotion rule (`allowed`, `promo_day:<weekday>`, `approval_required`, `not_allowed`), lifecycle
status (`candidate` -> `approved` -> `joined` -> `paused` / `retired`), per-group cooldown and weekly cap,
and who verified it when.

- Candidates come from research (this file's appendix, later the research stage). **The system never
  joins a group.** The operator requests to join as the Page, then marks it `joined` on the dashboard.
- Only `joined` groups whose rule permits a share today receive tasks.
- A group that removes a share, or whose admin declines it, is paused automatically after one such
  report, and a human decides whether it returns.

### 2. The rotation (deterministic, no model call)

Runs when a Facebook publication is confirmed `published` (`publications.status`). For each post it
picks up to **two** groups (operator decision 2026-10-29, the looser caps):

- eligible: `joined`, the rule allows it today, the cooldown since the brand last shared there has
  passed (5 days), and under the group's weekly cap;
- Page-wide cap on total group shares per day (4), across all groups;
- least recently shared first; ties broken by a stable hash, so the same input gives the same answer;
- a post with no eligible group simply gets none (that is the anti-spam rule working, not an error).
  (An earlier draft said "never the same post to two groups on the same day"; it contradicted the
  operator's 2-groups-per-post cap and was dropped on 2026-10-29.)

Stage 3-5 cost discipline (CLAUDE.md): this is a bounded function, not agent deliberation.

### 3. The intro line (one bounded copy call per task)

Each share gets a short line written for that group: what the post is and why this group might care. One
Sonnet call per task through the copywriter's existing path: compliance filter, the asset's
`must_never_imply`, ledgered under REQ-009. Never the same text for two groups. **REQ-002:** the intro is
AI-written text going to Facebook, where the disclosure lives in the words (D-49), so it carries the
disclosure like a caption does.

### 4. Delivery: Telegram card and dashboard tab

- Telegram: one card per task. Buttons: `📋 Copy intro` (Telegram `copy_text`, one tap to the
  clipboard, max 256 chars), `📘 Open post`, `👥 Open group`, then `✅ Shared` / `⏭ Skip` / `🚫 Declined`.
  The flow is a NATIVE share (open the Page's post -> Share -> Group -> pick it as the Page -> paste),
  so engagement accrues to the post the learning loop scores. One paste is the irreducible human step.
- `[M]` that a Page can pick a joined group in Facebook's Share sheet: Help Center says Pages can join
  and post in groups; the share-sheet path itself is confirmed on first live use.
- **Trap:** `publish/orchestrator.drain_operator_decisions` is the ONLY reader of Telegram button taps
  (the single-consumer rule). Share buttons must be new verbs in `_parse_decision_callback`, handled
  there. A second `getUpdates` poller would swallow approval taps.
- Dashboard: a "Share queue" tab with the same actions, plus the roster for adding and verifying groups.
- A task not acted on within 48 hours expires. A share days late is noise in the group.

### 5. Measurement

- `share_tasks` records each task and its outcome, so the dashboard can show shares per group and how
  often a group declines.
- **Decided (operator, 2026-10-29): mark and keep.** A group share adds reach the learning loop did not
  design, much like a boost (`publications.boosted_at` is excluded from scoring for that reason), but
  excluding every shared post would starve the cold-start loop. So: record `shared_to_groups_at` on the
  publication, keep scoring it, and revisit when there is enough data to compare shared and unshared
  posts. Shared vs unshared is a confound the learning loop must be able to see, not a reason to drop rows.

### 6. Tripwires (tests)

- Extend the REQ-003 static test: no module may call a Graph `/{group-id}/feed` endpoint, hold a
  `publish_to_groups` scope, or import a browser driver in the publish or share path.
- The rotation never assigns a group that is not `joined`, never breaks a cooldown or cap, and never
  gives one post to more groups than the cap.

## Spikes before building

1. ~~**Facebook post permalinks.**~~ **RESOLVED 2026-10-29, measured live.** `publications.platform_post_id`
   holds Zernio's id, not Facebook's, but `GET /v1/posts/{zernio_id}` returns
   `post.platforms[].platformPostId` and `post.platforms[].platformPostUrl` once the platform entry is
   `published`. Checked on one video (`https://www.facebook.com/watch/?v=<id>`) and one image post
   (`https://www.facebook.com/<pageid>_<postid>`): the two URL shapes differ, so store the URL Zernio
   returns and never construct one. One read-only call per published post, made when the share task is
   created.
2. **Can each Page join the groups?** A human, logged in, checks each candidate: privacy, rules, whether
   Pages may join, and post approval.

## Per-brand scope

| Brand | In scope? | Why |
|---|---|---|
| Gin Rummy Super | Yes, after manual group search | Facebook is its primary platform (45+ US women). Web search found no groups; Facebook's own Groups search is needed. Never casino or real-money groups. |
| Word Match | Yes, thin | Scrabble and word-game groups. Exclude groups run by competitors. |
| Blitzmate | Yes, best candidates | Several large chess groups; speed-chess clubs fit best. |
| E4 Chess Trainer | Adult learners only | No parent group was found that is not built around minors, and groups for minors are excluded. |
| ClickBid | **No** | Only spam dumps or no-promotion groups were found. A rewards app posted there reads as spam. |
| Oliver's VIP page | **No** | A members' lounge for about 196 existing VIPs. Public groups are the wrong audience. |

## Operator decisions needed before building

All three answered by the operator on 2026-10-29:

1. Caps: **the looser set.** Up to 2 groups per post, 4 Page shares per day, 5-day cooldown per group.
   The operator chose this over the 1 / 2 / 7-day default knowing it raises the spam-restriction risk;
   the per-group decline rate on the dashboard is the signal to tighten.
2. Scoring: **mark and keep** (section 5).
3. **Page only.** No personal-profile shares; groups that refuse Pages stay out of scope.

## Appendix: candidate groups found 2026-10-28

All `[M]`: from search snippets and third-party directories (mostly The Hive Index). No group page could
be loaded, so privacy and rules are unknown, and member counts are the directory's approximate figures.
No URL here was constructed. Every row needs the live check in spike 2.

**Word Match**
- NASPA Scrabble players discussion: facebook.com/groups/scrbblplyrs (listed on scrabbleplayers.org)
- Internet Scrabble Club (ISC) unofficial fan group: facebook.com/groups/2207520084/
- Board Game Revolution Community: facebook.com/groups/boardgamerevolution/ (~70K; weak fit)
- Scrabble Snippetz (UK; "the largest Scrabble Facebook group" per the ABSP glossary; no URL found)
- Excluded: Scrabble GO Community Official (run by a competitor), ABSP groups (members only)

**Blitzmate**
- Focus Me Chess Club: facebook.com/groups/focusme.chess (weekly bullet and blitz events; best fit)
- Chessmaster World League: facebook.com/groups/chessmaster.worldwide (blitz tournaments)
- Chess Move of the Day: facebook.com/groups/geniuschessacademy/ (~205K)
- Universal Chess: facebook.com/groups/thechessfamily/ (~161K)
- Online Chess Master: facebook.com/groups/438543312946489/ (~99K)

**E4 Chess Trainer (adult learners)**
- Online Chess Master: facebook.com/groups/438543312946489/ (welcomes beginners)
- Universal Chess: facebook.com/groups/thechessfamily/
- Overlap with Blitzmate: one group must never receive both brands' shares close together. The rotation
  enforces the cooldown per group across brands, not only per brand.

**Gin Rummy Super** (searched again 2026-10-29):
- Rummy Club (RummyWorks community): facebook.com/groups/rummyclub (linked from rummy-club.org and
  meetup.com/rummyclub; organiser RummyWorks LLC, live rummy events; no real-money play mentioned). Seeded.
- Excluded: cardgames.io community (facebook.com/groups/cardgames.io.community), the official group of a
  free browser card-games site that offers gin rummy, i.e. a competitor. Same rule as Word Match's.
- Web search does not index most groups; Facebook's own group search is still needed.

Earlier note, 2026-10-28: none found by web search (the index returns publisher Pages, several of them
competitors; Gin Rummy Mania's Page advertises bets, so it is casino-adjacent). Manual search needed.

**ClickBid:** none suitable (see scope).
