---
spike: 002
idea: autonomous-multi-brand-media
name: tiktok-round-trip
type: standard
validates: "Given a TikTok developer app and a stored token pair, when the refresh cycle is exercised repeatedly and the process is killed at each point in it, then the system either holds a working token or knows it does not — never silently holds a dead one"
verdict: PARTIAL
related: []
tags: [tiktok, oauth, tokens, publishing, phase-02, req-015, req-002, req-032]
---

# Spike 002: TikTok round trip

Numbered to match `GSD_KICKOFF.md` §6 SPIKE-002, not GSD's own sequential ordering, so the
ID stays stable across documents.

## What This Validates

Given a TikTok developer app and a stored token pair, when the refresh cycle is exercised
repeatedly and the process is killed at each point in it, then the system either holds a
working token or knows it does not — never silently holds a dead one.

The kickoff frames this as the highest-probability silent outage in the whole system, and
it gates Phase 2. Brief §B7 ranks "token lifecycle breaking silently" as High severity.

## Research

Docs fetched 2026-08-24 from `developers.tiktok.com`. Everything below is transcribed from
the live pages, not recalled.

### OAuth

| Item | Value |
|---|---|
| Authorize | `GET https://www.tiktok.com/v2/auth/authorize/` |
| Authorize params | `client_key`, `scope`, `response_type=code`, `redirect_uri`, `state`, optional `disable_auto_auth` |
| Token | `POST https://open.tiktokapis.com/v2/oauth/token/`, `application/x-www-form-urlencoded` |
| Code exchange params | `client_key`, `client_secret`, `code`, `grant_type=authorization_code`, `redirect_uri`, plus `code_verifier` **for mobile/desktop only** |
| Refresh params | `client_key`, `client_secret`, `grant_type=refresh_token`, `refresh_token` |
| Response fields | `open_id`, `scope`, `access_token`, `expires_in`, `refresh_token`, `refresh_expires_in`, `token_type` |
| Access token life | `86400` — 24 hours |
| Refresh token life | `31536000` — 365 days |

### Content Posting

| Item | Value |
|---|---|
| Creator info | `POST /v2/post/publish/creator_info/query/` — **mandatory before a direct post**, per UX guidelines |
| Init | `POST /v2/post/publish/video/init/`, scope `video.publish` |
| Status | `POST /v2/post/publish/status/fetch/`, field `publish_id` |
| `post_info` | `privacy_level`, `title`, `disable_duet`, `disable_stitch`, `disable_comment`, `video_cover_timestamp_ms`, `brand_content_toggle`, `brand_organic_toggle`, `is_aigc` |
| `privacy_level` enum | `PUBLIC_TO_EVERYONE`, `MUTUAL_FOLLOW_FRIENDS`, `FOLLOWER_OF_CREATOR`, `SELF_ONLY` |
| `source_info` FILE_UPLOAD | `source`, `video_size`, `chunk_size`, `total_chunk_count` |
| `source_info` PULL_FROM_URL | `source`, `video_url` |
| Unaudited clients | "All content posted by unaudited clients will be restricted to private viewing mode." |

### Three findings that change what we build

**1. The brief's "single-use rotating refresh token" is not what the docs say.**

The brief (§B7 risk table, carried into REQ-015) describes TikTok's refresh token as
single-use rotating. The docs say something weaker:

> "The returned `refresh_token` may be different than the one passed in the payload. You
> must use the newly-returned token if the value is different than the previous one."

"May be different" documents that rotation *can* happen and that we must honour it. It does
not say rotation always happens, and it says nothing at all about whether the predecessor is
invalidated when it does. The refresh token is also valid for **365 days**, not daily — only
the *access* token is daily, which the brief got right.

Under the brief's own tagging this claim is `[M]`, not `[V]`. It was presented as verified.

Practical effect: the pessimistic design is still the correct one, so nothing is thrown
away. But the failure is less certain and less immediate than "you lose it and you're
locked out tomorrow", and the recovery path can legitimately *try* the old token instead of
going straight to a page. Both behaviours are now implemented and both are tested.

**2. Registered redirect URIs must be HTTPS.** They must also be absolute, static (no query
parameters), fragment-free, ≤512 chars, ≤10 per app. `http://localhost/...` is rejected, so
there is no purely-local OAuth path. This couples SPIKE-002 to REQ-032's public website
earlier than the roadmap implied — the site is not just an audit artifact, it is a
prerequisite for completing OAuth even once.

**3. `is_aigc` is the AI-disclosure field.** REQ-002 says the disclosure flag is always set;
this is the concrete field name on TikTok's side, and it lives in `post_info`. Now pinned
rather than assumed.

### Approaches considered for the token store

| Approach | Pros | Cons | Status |
|---|---|---|---|
| Write new tokens in one transaction after the POST | Simple, one write | The gap between "TikTok issued" and "we recorded" is invisible. A crash there is indistinguishable from never having refreshed. | Rejected — this is the silent-outage shape |
| Write-ahead intent marker, then POST, then persist + clear atomically | Crash in the dangerous window leaves durable evidence; startup can act on it | One extra transaction per refresh | **Chosen** |
| Keep N previous refresh tokens and try each on failure | Survives more crash shapes | Encourages double-spend; if TikTok does invalidate on rotation, replaying an old token may look like abuse | Rejected |
| Refresh eagerly on a timer, ignore crash windows | Trivial | Does not address the problem, just narrows the window | Rejected |

**Chosen approach** is the same outbox/intent pattern REQ-001 mandates for publishing. Worth
noting explicitly: two of the twelve invariants turn out to want the same primitive, which is
an argument for building it once in Phase 1 rather than twice.

## How to Run

Half A — no credentials needed, runs now:

```
cd .planning/spikes/002-tiktok-round-trip
python test_rotation.py        # 10 scenarios, headless
python harness.py              # http://127.0.0.1:8402 — click through the crashes
```

Half B — needs credentials, see `CHECKLIST-human-steps.md`:

```
python live_tiktok.py authorize
python live_tiktok.py exchange <code>
python live_tiktok.py rotate            # twice
python live_tiktok.py publish sample.mp4
python live_tiktok.py status <publish_id>
```

Pure stdlib throughout — `sqlite3`, `http.server`, `urllib`. No `pip install`, which also
sidesteps wheel availability on Python 3.14.3.

## What to Expect

`test_rotation.py` prints 10 scenarios, all PASS. The interesting one is #4: the process
dies after TikTok has issued a replacement token and before we record it, and the assertion
is not that we survive — we cannot — but that on restart we *detect* it and escalate.

In `harness.py`, click **Reset (pessimistic)** then **Crash after POST, before persist**.
Watch `held token dead on server` flip to `YES — locked out` while the in-flight marker
appears. Then click **recover()** and watch it page the operator instead of failing quietly.
Click **Reset (optimistic)** and repeat: identical code, unattended recovery.

## Observability

`TokenStore.log()` writes every state transition to an `events` table with ISO-ordered
timestamps and a category tag (`refresh.intent`, `refresh.post_ok`, `refresh.persisted`,
`recover.start`, `recover.repaired`, `recover.failed`, `preflight.refreshing`). The harness
renders the tail of it live; `store.events()` returns it as structured rows for export.

The `generation` counter on `tokens` is a monotonic refresh count. It exists so a scorecard
or health check can spot a channel whose token stopped rotating — a stalled generation is a
symptom of exactly the silent failure this spike is about.

## Investigation Trail

**Iteration 1 — read the docs before writing anything.** Fetched the OAuth page first. The
`refresh_expires_in = 31536000` value immediately contradicted my reading of the brief, which
had left me expecting a short-lived refresh token. Went back and re-read: the brief says the
*access* token expires daily, which is right, and separately calls the refresh token
single-use rotating, which the docs do not support. Logged as a correction rather than
quietly designing around it.

**Iteration 2 — tried to design a localhost OAuth callback, hit the HTTPS rule.** Fetched
the Login Kit page to confirm the authorize parameters and found the redirect URI rules. This
killed the simplest possible half-B harness. Rather than work around it with a tunnel I
treated it as a finding: it moves the public website onto Phase 2's critical path, which is
worth knowing now rather than in week 4.

**Iteration 3 — first token store draft persisted after the POST in a single transaction.**
Wrote scenario 4 against it and it passed trivially, which was the tell: the assertion was
"the store still holds the old token", which is true and useless. The system had no way to
know the old token was dead. Rewrote around the write-ahead marker so the dangerous window
leaves evidence, then rewrote scenario 4 to assert on *detection* rather than on state.

**Iteration 4 — realised the mock was smuggling in an assumption.** The first mock always
rotated and always invalidated. That bakes the brief's unverified claim into the test
fixture, which would have made the spike agree with the brief by construction — the exact
"launder an `[M]` into a fact" failure the project is trying to avoid. Made both behaviours
configurable and added scenarios 5 and 8 for the other readings. Scenario 5 is the one that
shows the design is correct under *both*, which is what lets Phase 2 proceed without the
live answer.

**Iteration 5 — edge cases.** Added the network-failure case (9), because a connection reset
is genuinely ambiguous: TikTok may or may not have processed the request, and assuming either
way is wrong. Added the concurrent-refresh guard (7) after noticing that a scheduled job and
a pre-flight check could both fire a refresh. Added the partial-write case (6) to confirm
SQLite's rollback actually covers the token row and the marker deletion together — it does,
because they are in one transaction.

**Iteration 6 — built the UI.** The headless output proves the property but does not convey
it. Seeing `held token dead on server: YES — locked out` next to a populated marker makes the
design's whole argument in one screen.

## Results

**Verdict: PARTIAL.** Half A is VALIDATED with evidence. Half B is BLOCKED on credentials
and a public HTTPS endpoint — not failed, not attempted.

### Validated

- Transactional refresh persistence holds under every crash point tested: before the POST,
  after the POST, inside the commit, and on an ambiguous network failure. 10/10 scenarios.
- The dangerous window (crash after TikTok issues, before we record) cannot be eliminated,
  but it is always *detected on restart* and escalated. It is never silent. That is the
  property REQ-015 actually needs.
- The design is correct under both readings of TikTok's rotation semantics, so Phase 2 does
  not block on resolving the ambiguity.
- Double-spending a refresh token is structurally prevented by the marker's primary key.
- Rotation exercised twice, as the kickoff requires — against the mock. Scenario 2 asserts a
  three-token chain with the store holding the newest and both predecessors dead.

### Not validated

- No live OAuth, no live publish, no live rotation. The kickoff's literal ask — "publish one
  video via the Content Posting API in `SELF_ONLY` mode" — is untouched.
- Whether TikTok actually rotates on every refresh, and whether it invalidates the
  predecessor, remain open. `live_tiktok.py rotate` prints the answer when run.
- Chunked upload is unexercised. The harness uses a single chunk; the real path needs the
  chunk-size rules for larger files.

### Surprises

- The refresh token lives a **year**, not a day. This materially lowers the severity of the
  risk as the brief describes it — a rotation bug is recoverable for a long time, not
  overnight — though the lockout shape is unchanged.
- `creator_info` is a **mandatory** pre-flight call before any direct post, for UX-guideline
  compliance. It is not optional and not mentioned in the brief. Phase 2's publish path needs
  it as a step, not an afterthought.
- The AI-disclosure field is `is_aigc`, a plain boolean in `post_info` — simpler than
  expected, and it means REQ-002's TikTok half is a one-field assertion.
- REQ-001 (publish idempotency) and REQ-015 (token rotation) want the *same* outbox primitive.
  Building it once in Phase 1 as shared infrastructure is cheaper than twice.

### Impact on the roadmap

- **Phase 2 gains a dependency on the public website.** It was scheduled as parallel audit
  work; the HTTPS redirect rule makes it a prerequisite for OAuth. Worth reflecting in the
  Phase 2 plan.
- **Phase 1 should build the outbox/intent primitive generically**, since two invariants need
  it.
- **REQ-015's wording should be corrected** — "single-use rotating" overstates what TikTok
  documents. The requirement's verification contract is unaffected and already matches what
  was built.
