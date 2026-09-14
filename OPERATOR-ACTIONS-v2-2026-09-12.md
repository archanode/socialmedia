# Operator actions — v2 (restructured 2026-09-12)

Supersedes `OPERATOR-ACTIONS-2026-09-11.md`. Same underlying work, re-ordered by
dependency, with per-step verification and rollback, five newly-identified blockers,
and a consolidated credentials table.

**Nothing in the original was dropped.** Every original section maps to a stage below;
the mapping is itemised in the Change Log at the end.

---

## How to read this file

Each action is tagged with its provenance:

| Tag | Meaning |
|---|---|
| `[ORIG §n]` | Carried over from section *n* of the 09-11 file, substantively unchanged |
| `[REVISED §n]` | Carried over but the instruction, value, or method changed — the reason is stated inline |
| `[NEW]` | Not in the 09-11 file at all; added because it blocks or invalidates something that was |
| `[TBD→CC]` | A gap I could not fill without repo access — Claude Code must fill it before this file is executable |

Every action has four fixed fields: **Why** / **Do** / **Verify** / **Rollback**.
If a step has no Verify you cannot know it worked; if it has no Rollback you cannot
undo it. Both were missing from the original for 8 of 9 sections.

**Stages are dependency-ordered. Do not skip forward.** The original file's ordering
put every multi-day lead-time item last and the highest-risk irreversible action
(three cadences live + service restart) third.

---

## Status board

> **Verified against the code and the live database 2026-09-14.** The board shipped
> with every box unchecked and stayed that way while the work was done; eight rows
> below were already true on disk. Genuinely open: 4.3, Stage 0, Stage 3, 5.x, 6.x,
> 7.x. Trust the code, not a tick.

| # | Action | Blocks | Owner | Status |
|---|---|---|---|---|
| 0.1 | Meta app permissions + review | 7.1, 7.3, 7.5 | | ☐ |
| 0.2 | TikTok dev app + brand account | 7.6 | | ☐ |
| 0.3 | Proxy decision (incl. ToS risk gate) | 7.4 | | ☐ |
| 0.4 | Branded short domain | 7.1 | | ☐ |
| 1.1 | Boost-contamination flag (code) | 4.3 | Claude Code |✅ 2026-09-12 — migration 031, ops/boosts.py, learning/scoring.py |
| 1.2 | Page-level CTA redirect row (code) | 7.1 | Claude Code |✅ 2026-09-12 — migration 032; fb_page_cta row 8f543c1a-d5a1-42f4-b588-f4eea86405b2 |
| 1.3 | Resolve hot-reload vs restart | 4.x | Claude Code |✅ answered in Open questions §1 |
| 1.4 | Config validation command (code) | 2 | Claude Code |✅ 2026-09-12 — `python -m ops.validate_invariants` |
| 1.5 | Comment dry-run + kill switch (code) | 7.5 | Claude Code |✅ 2026-09-12 — migration 033, community/ingest.py |
| 2 | Ratify governance values | 3, 4 | Operator |✅ 2026-09-12 — all 18 getters resolve; 4 changed values accepted |
| 3 | Reconcile governance-test knot | 4 | Claude Code + ratify | ☐ |
| 4.0 | Pre-flight data + credit check | 4.1–4.3 | | ☐ |
| 4.1 | research_trigger_enabled | 4.2 | |✅ 2026-09-12 — enabled, cadence observed firing |
| 4.2 | strategy_trigger_enabled | 5.2 | |✅ 2026-09-12 — enabled, cadence observed firing |
| 4.3 | learning_trigger_enabled | — | | ☐ |
| 5.1 | Install-sensor end-to-end test | north-star decision | | ☐ |
| 5.2 | First real cycle → `/gsd:verify-work` | criteria 1/3 | | ☐ |
| 6.1 | Watchdog scheduled task | — | | ☐ |
| 6.2 | External dead-man heartbeat | — | | ☐ |
| 7.1 | FB page CTA button | — | | ☐ |
| 7.2 | Meta social-casino policy check | 7.3 | | ☐ |
| 7.3 | Paid campaigns live | — | | ☐ |
| 7.4 | Seed competitor rows | research lane | | ☐ |
| 7.5 | Comment transport go-live | — | | ☐ |
| 7.6 | TikTok channel activation | — | | ☐ |

---

# STAGE 0 — Start the clocks today

These four cost money or wait on someone else's review queue. Each is days, not
minutes. In the 09-11 file they were §3/§4/§6/§8 — i.e. last. Start them before
touching any config.

## 0.1 Meta app: request every permission the system needs, in one submission `[NEW consolidation of §3 + §9]`

**Why.** §9's comment replies and §3's ad automation both need App Review, and the
09-11 file never named the permissions or acknowledged the review lead time. Submitting
twice doubles the wait.

**Do.** In the Meta app tied to the Gin Rummy Super page, request in a single App Review
submission:

| Permission | Needed for | File section |
|---|---|---|
| `pages_manage_posts` | publishing (already live — confirm still granted) | existing |
| `pages_read_engagement` | comment ingestion, engagement-rate scoring | 4.3, 7.5 |
| `pages_manage_engagement` | posting comment replies | 7.5 |
| `pages_read_user_content` | reading commenter content on own posts | 7.5 |
| `ads_management` *or* `ads_read` | campaign/boost reporting back into the system | 7.3 |
| `business_management` | if the page is under a Business Manager | 7.1, 7.3 |

Choose `ads_read` over `ads_management` if boosts stay manual in Ads Manager — the
review bar is lower. Record the decision here: `<ads_read | ads_management>`.

**Verify.** Graph API Explorer with the page token returns a non-empty result for
`/{page-id}/conversations` (or `/{post-id}/comments`) and the app dashboard shows each
permission as *Live*, not *Advanced access requested*.

**Rollback.** N/A (additive). If review is rejected, 7.5 stays dry-run-only and 7.3
stays fully manual with no automated reporting — the system degrades, it does not break.

## 0.2 TikTok developer app + brand account `[ORIG §6]`

**Why.** Only path to the TikTok channel; Phase 2.1 is built and mock-proven.

**Do.** Register the developer app and the brand account. Content Posting API access
requires audit — budget for that, don't treat this as a same-day item.

**Priority note `[NEW]`.** GRS targets US women 45+. Facebook is where that audience
is; TikTok skews younger and the content pipeline is tuned for the FB page. I'd hold
TikTok behind Stage 7 being green on Facebook rather than in parallel — the risk is
splitting the learning signal across two channels before either has enough own-channel
observations to beat the pooled prior (see 2's `pooling_shrinkage_k`).

**Verify.** Audit approved and a test post publishes through the API to the brand
account — not just app credentials issued.

**Rollback.** Leave the channel disabled in config; nothing else references it.

## 0.3 Scrape proxy — decision, not just purchase `[REVISED §8]`

**Why.** Scrape jobs refuse without a configured proxy, by design (identity
isolation). The 09-11 file treats this as a purchase.

**Risk the original did not name `[NEW]`.** Proxy-driven scraping of Facebook pages
violates Meta's terms. The isolation note in §8 is about scrape hygiene — it does not
address what a flag would cost you, and the asset at risk is adjacent to the page and
ad account this entire system depends on. Losing the page loses everything; competitor
benchmark data is a nice-to-have that feeds one prior (`competitor_prior_weight: 3`,
deliberately the weakest seed in the config).

**Do.** Make an explicit decision and record it here before spending:

- **Option A — don't scrape.** Seed competitor context manually or from public
  Graph/Page-transparency data, accept a thinner competitor prior. Zero account risk.
- **Option B — scrape, fully isolated.** Separate residential proxy, separate browser
  identity, no credential, no device or IP overlap with anything that has ever touched
  the GRS page or ad account. Never authenticated. Accept the residual risk knowingly.

Decision: `<A | B>` — decided by `<name>` on `<date>`.

If B: proxy is the machine-scoped secret `research_proxy_url` (format `scheme://user:pass@host:port`) — see CC answer 9, not a YAML key.

**Verify.** A single scrape job completes and writes rows, and the identity used is
provably disjoint from the publishing identity (different IP recorded in the job log).

**Rollback.** Clear the proxy config key — the lane returns to refusing, which is the
safe state. If the page or ad account is ever restricted, treat the scrape lane as the
first suspect and kill it before anything else.

## 0.4 Branded short domain `[REVISED §4]`

**Why.** `/g/<uuid>` on `media-agency-ops.vercel.app` reads as an agency ops host, not
a game. Hurts link trust and CTR.

**Do.** Buy a short branded domain and attach it to the same Vercel project. Note:
`ginrummy.super` in the original is illustrative — `.super` is not a usable TLD. Use a
real one (`.app`, `.game`, `.gg`, `.link` or a short `.com`).

**Two things the original missed `[NEW]`.**
1. **Keep `media-agency-ops.vercel.app` resolving permanently.** Every already-published
   caption points at it. Do not repoint or retire it — leave the `/g/` route live on both
   hosts, or 301 the old host to the new one.
2. **Mark the cutover date.** Click data will split across two hosts. Record the switch
   timestamp so Stage 5 and any CTR comparison knows where the discontinuity is.

**Verify.** `curl -sI https://<new-domain>/g/<known-uuid>` and the same on the old host
both return the same redirect target. Both appear in the redirector's own logs.

**Rollback.** Revert the one-line attribution-builder change; old host still works, so
nothing published is ever orphaned.

---

# STAGE 1 — Code blockers that must land before governance goes live `[NEW]`

None of these five are operator actions. They are in this file because each one
invalidates or blocks something the 09-11 file told you to do. Hand this stage to
Claude Code.

## 1.1 Flag boosted posts and exclude paid lift from the learning signal — BLOCKS 4.3

**Why.** §3 has you manually boosting posts the dashboard flags at ≥6% engagement rate
at 24–72h, while §2 turns on a learning loop that ranks posts by engagement. Paid reach
inflates engagement on exactly the posts the loop already believes are winners, and the
loop reads that inflation as confirmation. Two or three cycles and the playbook rules
(threshold 0.80) are built on paid lift misread as organic quality. This is a
self-reinforcing measurement error, not a data-quality nuisance.

**Do (code).**
- Add to the post record: `boosted_at`, `boost_spend`, `boost_ended_at`.
- The learning/scoring stage either (a) excludes any post whose scoring window overlaps
  a boost, or (b) scores only the pre-boost 0–24h window. Pick one, state it in the
  config, make it a governance key if it involves a judgement call.
- The boost-candidate surface writes the flag when the operator records a boost — so
  7.3 has a place to log it.

**Verify.** A test post with a boost record is provably absent from (or truncated in)
the learning stage's input set; a unit test asserts it.

**Rollback.** Leave `learning_trigger_enabled: false` until this lands. That is the
actual rollback — running the loop on contaminated data is not recoverable by flipping a
flag later, because the playbook rules it wrote persist.

## 1.2 Create the page-level CTA redirect — BLOCKS 7.1

**Why.** §3 says point the page button at `https://media-agency-ops.vercel.app/g/…`.
The ellipsis is not pasteable. If `/g/<uuid>` rows are per-post attribution, there is no
stable page-level link, and nobody has been assigned to make one.

**Do (code/DB).** Create one durable redirect row representing the page CTA (source =
`fb_page_cta`, no post association) and output the literal URL. On the branded domain
from 0.4 if it exists by then, otherwise the Vercel host — either way a URL that never
needs changing again.

**Verify.** The URL is recorded here: `<paste the literal URL>`, resolves to the store
listing, and produces a click row distinguishable from post clicks.

**Rollback.** Point the page button at the plain store listing; you lose CTA click
attribution, nothing breaks.

## 1.3 Resolve the hot-reload vs restart contradiction — AFFECTS all of Stage 4

**Why.** §2 says restart the orchestrator "because the config is cached in-process."
§1b says this session shipped an *invariants hot-reload* change with a `refresh=`
signature. Both cannot be fully true. Restarting is the single riskiest step in the
original file, and if reload works it is unnecessary.

**Do.** Claude Code answers, in writing: does editing `config/invariants.yaml` take
effect without a restart — for **all** keys, or only the governance getters and not the
`*_trigger_enabled` cadence flags? **ANSWERED — CC answer 1:** governance getters hot-reload (no restart); the five `*_trigger_enabled` flags are read once at scheduler build and DO need `nssm restart`.

**Verify.** Edit one harmless key, observe the new value in a running process without
restarting. If it does not appear, the restart is required and Stage 4 keeps it.

**Rollback.** N/A — this is a question, not a change.

## 1.4 Ship a config validation command — BLOCKS 2

**Why.** Stage 2 has you hand-editing 12 keys including a three-level nest. A tab, a
quoted `"0.80"`, a mis-indented `nano:` — the original file gives you no way to find out
before a background cadence swallows it.

**Do (code).** One command, e.g. `python -m ops.validate_invariants`, that:
- loads the YAML and fails loudly on parse error;
- calls **every** governance getter and prints `key → resolved value → type`;
- exits non-zero if any getter still refuses, listing which;
- type-checks the set values (floats are floats, ints are ints, booleans are booleans).

**`python -m ops.validate_invariants`** (built, commit `ac3305a`; baseline today: 5 set / 13 refusing). See CC answer 2.

**Verify.** Run it on today's `main` before editing: it should report exactly the 12
nulls as refusing. That is your baseline.

**Rollback.** N/A (read-only tool).

## 1.5 Comment dry-run mode and global kill switch — BLOCKS 7.5

**Why.** §9 frames go-live as wiring a transport. The missing half is policy. This is a
brand page for players aged 45+; an automated reply that lands wrong on a complaint is a
public, screenshot-able mistake. The original has no staging period, no off switch, and
no rule about which comments are ineligible.

**Do (code).**
- `comment_reply_mode: dry_run | live` — dry-run logs the exact intended reply text and
  target without sending.
- A global kill switch that stops all reply sending in one config flip, readable without
  a restart (see 1.3).
- Ineligibility rules, fail-closed: negative sentiment → never auto-reply, queue for a
  human; anything matching a blocklist (refunds, payments, account loss, abuse, minors)
  → never auto-reply; one reply per comment, ever, enforced by a sent-log.
- Per-hour reply cap, and a log of every reply actually sent.

**Verify.** 72 hours in dry-run on live comment volume; you read the log and agree with
what it *would* have sent before flipping to live in 7.5.

**Rollback.** Flip to `dry_run`, or the kill switch. Already-posted replies cannot be
rolled back — which is why the dry-run period is mandatory, not optional.

---

# STAGE 2 — Ratify the governance values `[REVISED §1]`

`config/invariants.yaml` is HUMAN-EDITED ONLY (REQ-008). 12 fail-closed nulls hold the
learning loop, pooling, step-change detection, competitor priors, playbook rules, the
correlation audit and autonomy graduation in REFUSING.

**A note on what ratification means `[NEW]`.** The permission layer refused this
session's edits because these values are supposed to carry human judgement. Pasting a
pre-written block of all 12 satisfies REQ-008 in letter only. Four of the 09-11 values
have defects I would not sign; they are marked **CHANGED** below with the reasoning.
Reading those four and deciding for yourself is what makes the ratification real —
including overruling me.

**Before you edit:** `git add config/invariants.yaml && git commit -m "invariants: pre-ratification snapshot"` —
so there is a revert point. The 09-11 file suggested a dated comment; a commit is the
thing that actually lets you undo.

## The values

```yaml
evidence_thresholds:            # was {} — 0.9 credible level is 06-RESEARCH's own pair
  percentile_rank:
    credible_level: 0.9
    target_halfwidth: 0.1
  composite_score:
    credible_level: 0.9
    target_halfwidth: 0.1
  breakout_rate:
    credible_level: 0.9
    target_halfwidth: 0.04        # CHANGED from 0.1 — see note A

pooling_shrinkage_k: 20         # CHANGED from 10 — see note B

step_change_freeze_cycles: 1    # unchanged — smallest window that freezes anything

step_change_sensitivity: 4.0    # unchanged — 4.0 MADs ~= 2.7 sigma

competitor_prior_weight: 3      # unchanged — weakest defensible seed

account_tier_boundaries:        # unchanged — bucketing constants only
  nano: 0
  micro: 1000
  mid: 50000
  macro: 500000
  mega: 1000000

playbook_rule_threshold: 0.80   # unchanged — REQ-006's "~80%"

persona_tuning_requires_calibration: true        # unchanged — armed, still refuses
                                                 # until matured post_scores exist

persona_calibration_improvement_threshold: 0.05  # unchanged — >=0.05 MAE reduction

pairwise_correlation_ceiling: 0.15  # CHANGED from 0.3 — see note C

autonomy_graduation:
  min_cycles: 40                # CHANGED from 20 — see note D
  pass_rate_threshold: 0.85     # unchanged
  approval_rate_threshold: 0.90 # unchanged
```

### Note A — `breakout_rate.target_halfwidth`: 0.1 → 0.04

A 0.9/0.1 pair applied unchanged to three metrics is the tell that the halfwidth was
never scaled to each metric's range. If breakout rate is a low-single-digit percentage,
a ±0.10 credible interval is **wider than the metric's entire plausible range** — the
criterion is satisfied by almost any sample and proves nothing. Halfwidth must be
proportionate to the scale being measured. 0.04 if breakout rate sits around 3–8%;
`[CC answer 3: OPEN — zero matured post_scores today, so no observed rate; keep `breakout_rate.target` unset until the first cohort matures. The 0.04 halfwidth is a precision requirement, not a target.]` — set it to roughly half
that value.

### Note B — `pooling_shrinkage_k`: 10 → 20

The 09-11 comment states this is *half of REQ-005's lower bound*. It is the only value
in the file that knowingly contradicts a documented requirement, and it errs in the
direction that hurts most at cold start: less shrinkage means channel estimates chase
own-channel noise as soon as ~10 observations exist. With no track record, you want
*more* weight on the platform parent, not less. Use REQ-005's bound (20) until roughly
50 real own-channel posts have matured, then revisit deliberately.

### Note C — `pairwise_correlation_ceiling`: 0.3 → 0.15

The design measures Cramér's V at 0.03–0.07. A ceiling at 0.3 is described as "~4x
headroom", but for a *drift alarm* headroom is the defect: the alarm cannot fire until
drift is already 4–10x the designed level, i.e. long after you'd want to know. 0.15
still clears the observed band by 2x and actually fires early. If 0.15 proves noisy,
raise it with evidence — that is a better failure mode than an alarm that never sounds.

### Note D — `autonomy_graduation.min_cycles`: 20 → 40

With 20 observations, a 0.90 approval threshold cannot distinguish a true rate of 0.85
from 0.95 — the gate passes or fails on sampling noise, and what it gates is *the system
acting without you*. 40 roughly halves the confidence interval. Alternative if 40 cycles
is too slow: keep 20 but treat all three thresholds as **necessary and not sufficient**,
with an explicit human sign-off required on top. Pick one and record it.

Decision record: values set by `<name>` on `<date>`; changed from the 09-11 proposal:
`<list>`.

**Verify.** Run 1.4's validation command. Every one of the 12 keys resolves, with the
right type, and nothing still refuses. Then `git diff` and read your own change.

**Rollback.** `git revert` the ratification commit. Every getter returns to REFUSING,
which is the designed safe state — the system stops rather than guesses.

---

# STAGE 3 — Reconcile the governance-verification test knot `[REVISED §1b]`

## What this is

`config/invariants.yaml` is guarded by a self-documenting suite in
`tests/test_strategy_cycle.py` (the `NULL_KEY_REFUSALS` inventory,
`test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk`,
`test_each_null_keys_getter_refuses…`, `test_a_criterion_gated…`,
`test_the_calendar_stage_refuses_while_the_exploration_floor_is_null`,
`test_every_cycle_proof…`) plus tripwires in ~6 other files. **By design these go red
the moment an operator sets a null governance key.** Eight are red on `main` right now
and were before the 09-11 session — they fired for the keys set on 2026-09-08
(`exploration_floor`, `competitor_median_min_n`, `higgsfield_credit_reserve_floor`) and
for the Phase 7/8 keys the inventory never learned (`autonomy_graduation.*`,
`persona_*`). Stage 2 will fire more. Total ≈15 tests across ~7 files, all one class: a
guard that fires because a human ratified a governance number. None are defects.

## Why this is not your homework `[REVISED — the original assigns this to you]`

The 09-11 file says the suite is "built to force" a by-hand pass. The deliberate
decision was the one you made on 2026-09-08 when you set those keys, and the one you
make in Stage 2. Reconciling an inventory to the new config state is mechanical
bookkeeping; the tripwire's intent is a *conscious ratification*, not a rule about whose
fingers type the diff. A reviewed commit that you approve satisfies the same intent.

The cost of leaving it as homework is concrete: the suite stays red, and a suite that is
normally red stops reporting real breakage — which is the sensor you most need once
Stage 4 puts three cadences into production.

## Do — hand this to Claude Code as ONE reviewable commit

Scope, exactly as the original describes it (this part is correct and unchanged):

- Delete the **13** `resolve_exploration_floor` monkeypatch sites and their shared
  markers (the floor is real now — 0.15 — so tests need not supply it).
- Rewrite `CRITERION_EVIDENCE[1]` and `[3]`: their `not_proven` text says REQ-012 is
  "not in force because exploration_floor is null" and that competitor scoring refuses
  because `competitor_median_min_n` is null. **Both keys are set.** Set
  `depends_on_null_key=None` and update the text.
- Reconcile `NULL_KEY_REFUSALS` to disk: remove the three set keys, add the Phase 7/8
  nulls (`autonomy_graduation`, `persona_*`), and — **after Stage 2** — remove everything
  Stage 2 sets. The cross-check's expected set becomes whatever is genuinely still null
  on disk. (The 09-11 file predicted `{"pairwise_correlation_ceiling"}`; if Stage 2 sets
  it, the expected set is empty and `test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk`
  must handle an empty inventory — a case it has likely never been run against.
  `[CC answer 11: the Stage 3 commit handles the empty inventory explicitly.]`)
- `test_the_calendar_stage_refuses_while_the_exploration_floor_is_null` must now
  monkeypatch the floor **to null** — its premise, an unset floor on disk, is gone.
- Same pattern, same fix, in: `test_credit_floor.py::test_the_repo_ships_the_floor_unset_so_the_operator_must_decide`
  (floor is 300); `test_research_stage.py:1384` (`competitor_median_min_n` is 10);
  `test_strategy_cascade.py::test_the_calendar_stage_refuses_while_the_exploration_floor_is_unset`;
  `test_scoring.py::test_an_unset_floor_refuses_before_touching_any_row` and
  `::test_the_config_getter_is_still_unset`;
  `test_learning_cycle.py::test_every_phase_6_governance_getter_still_refuses[competitor_median_min_n]`
  and `::test_the_inventory_covers_every_phase_6_getter_the_settings_module_has`
  (the Phase 6 getter inventory needs the same reconciliation as Phase 5).
- `test_the_two_keys_phase_5_owns_are_the_two_its_criteria_cite` asserts the inventory
  and the criterion map name the *same* keys — so a partial reconcile fails, by design.
  It must end green, not skipped.

**Two hard constraints on the commit.**
1. Not one production code path changes. Tests and inventories only. If a production
   change looks necessary, stop and raise it.
2. **Criteria 1 and 3 must NOT be marked proven.** Their remaining gap is that no real
   production cycle has ever built a calendar on the invariant path — every proof today
   supplies the floor as a test argument. Setting the floor made that *runnable*; only an
   actual un-monkeypatched cycle proves it. Asserting it before that run exists is
   exactly the "promote an unconfirmed claim to certainty" failure CLAUDE.md names as
   this project's most likely death. That proof is step 5.2, after a real cycle.

**Verify.**
- Before: `pytest -q` output and the exact failing node IDs, recorded here.
- After: full suite green — or the only remaining failures are unrelated, named, and
  explained. The count moves to zero for this class.
- You read the diff and confirm no production file and no criterion-proven flag moved.

**Rollback.** Single commit → `git revert`. Red tests are a loud, harmless state.

---

# STAGE 4 — Enable the dark cadences, one at a time `[REVISED §2]`

The 09-11 file flips all three at once and restarts. Three previously-dark cadences
going live simultaneously against a cold-start system, with no observation plan, means
the first failure is unattributable. Stage them.

## 4.0 Pre-flight `[NEW]`

**Do, and record the answers:**
- **How many posts have matured `post_scores` right now?** `SELECT count(*) FROM post_scores WHERE matured_at IS NOT NULL;` — **today: 0** (cold start). CC answer 4.
  The learning loop needs something to learn from. Below roughly 10–20, with
  `pooling_shrinkage_k: 20` and `competitor_prior_weight: 3`, its output is
  *prior-driven by design* — correct behaviour, but do not read the first cycles as
  learning. If the answer is near zero, defer 4.3 regardless of 1.1.
- **What does one full cycle cost?** Research + generation call paid APIs;
  `higgsfield_credit_reserve_floor` is 300. Going from two live cadences to three
  changes the burn rate. `[CC answer 5: daily cap = REQ-009 spend cap with `spend_cap_window_days: 1` (now $300/7d); credit rate 0.033 $/credit; per-cycle burn is UNMEASURED — set a $15–20/day cap first, then read cost_ledger.]`
  Set a daily cap **before** 4.1, not after the first surprise invoice.
- **Where do cycle logs land, and what string proves a cadence registered and fired?**
  `[CC answer 6: proof is the `events` table — `stage.completed`/`stage.failed`; job ids `trigger:<stage>`; text logs in `logs\service.log`.]` — you need this for every Verify below.

## 4.1 Research

```yaml
research_trigger_enabled: true   # was false — publish+generation already run on cadence;
                                 # research must feed them or every post ships from a
                                 # static plan
```

**Prerequisite.** 0.3 decided. If Option A (no scraping), the competitor lane will keep
refusing — expected, not a failure. If Option B, 7.4's seeds should exist first or the
lane has nothing to queue.

**Do.** Set the one flag. Restart only if 1.3 says a restart is needed.

**Verify.** Watch **one full cycle**: the trigger registered, it fired at the expected
time, it completed, and it wrote rows. The only expected refusals are the ones you chose
(proxy/competitor). Credits consumed matches the 4.0 estimate within reason.

**Rollback.** Flip to `false`, restart if required. Nothing downstream depends on the
research rows yet.

## 4.2 Strategy

```yaml
strategy_trigger_enabled: true   # was false — its stated reason ("nothing consumes a
                                 # calendar") is obsolete: generation_trigger_enabled
                                 # is true
```

**Prerequisite.** 4.1 observed clean for one cycle.

**Verify.** A calendar is produced **on the invariant path, un-monkeypatched** — this is
the artifact 5.2 needs. Generation consumes it. Confirm posts now ship from a live
calendar, not the static plan.

**Rollback.** Flip to `false`; generation falls back to the static plan.

## 4.3 Learning — GATED ON 1.1

```yaml
learning_trigger_enabled: true   # was false — real posts now exist and mature; the
                                 # governance numbers are set in Stage 2
```

**Do not enable until 1.1 (boost-contamination flag) has landed and 4.0 says there is
real matured data.** The learning loop writes playbook rules that persist; a loop trained
on paid-inflated engagement does not un-train when you flip the flag back.

**Verify.** One cycle: the loop consumes only clean (non-boosted, or pre-boost-window)
scores; any rule it proposes at threshold 0.80 is one you can read and agree with;
`persona_tuning_requires_calibration: true` still correctly refuses if calibration data
is absent.

**Rollback.** Flip to `false` **and** review/revert any playbook rule written during the
window. Note that as a real rollback step — flag-flipping alone is not sufficient here.

---

# STAGE 5 — Prove the sensors

## 5.1 Install sensor, end to end `[REVISED §5]`

**Why.** The Singular bio link measured **zero** organic installs attributed in 180
days. Until that is explained, clicks are the honest north-star sensor and installs are
a REQ-011 hypothesis.

**What was wrong with the original test `[NEW]`.** "Tap the link, install, check whether
it shows up" — as a five-minute test — is designed to return a false negative.
Attribution is not real-time, and checking immediately will show zero on a correctly
wired link. You would then learn nothing about *which* of link config, referrer
passthrough, SKAN, or Singular setup is broken.

**Do — the corrected test.**
1. Fresh device or reset advertising identifier. Record the exact timestamp (with
   timezone) and which host you tapped (0.4 split matters).
2. Tap the `/g/` link. **Before installing, confirm the click was recorded in the
   redirector's own log.** If it is not, the problem is upstream of Singular and nothing
   after this step is informative.
3. Confirm the same click appears in Singular's raw click log (not the aggregated
   report).
4. Complete the install; open the app once.
5. Check attributed installs at **+24h and again at +48h**, in Singular raw data, not
   only the dashboard.
6. Record the outcome at each of the four checkpoints — click-log, Singular click,
   install +24h, install +48h. The first checkpoint that fails is the diagnosis.

**Verify.** Either an attributed install appears (installs graduate from hypothesis to
sensor) or you have a named broken checkpoint. "It didn't show up" without a checkpoint
is not a result.

**Rollback.** N/A — keep clicks as the north-star sensor until a checkpoint chain
completes clean.

## 5.2 Prove criteria 1 and 3 with a real cycle `[ORIG §1b, promoted to its own step]`

**Why.** Criteria 1/3 cannot be marked proven by editing tests. The gap is that no real
production cycle has built a calendar on the invariant path.

**Do.** After 4.2 has produced at least one un-monkeypatched calendar in production, run
`/gsd:verify-work` against the actual run — not the test suite.

**Verify.** The proof cites a real cycle ID, timestamp, and artifact. If it cites a test,
it is not the proof.

**Rollback.** Leave the criteria unproven. That is a true statement about the system and
costs nothing.

---

# STAGE 6 — External resilience

## 6.1 Watchdog scheduled task `[REVISED §7]`

**Why.** `ops/watchdog.py` is the dead-man's switch for the one previously-silent
failure class: the whole orchestrator process, or its DB connection, dying. It must run
outside the service it watches.

**Do.** Run once, elevated. The command belongs **in this file**, not only in a module
docstring — a one-time elevated action should not require going to find it:

```
See CC answer 7 for the verbatim `schtasks /Create /TN "MediaSystemWatchdog" ...` command.
```

Shape, for reference:

```
schtasks /Create /TN "MediaSystemWatchdog" /TR "\"<python.exe>\" \"<repo>\ops\watchdog.py\"" ^
  /SC MINUTE /MO 5 /RU SYSTEM /RL HIGHEST /F
```

**Three settings `schtasks` cannot set from the CLI `[NEW]` — do these in Task Scheduler
GUI or via an XML import, or the watchdog will have silent gaps:**
- **Run whether the user is logged on or not** (`/RU SYSTEM` covers this; verify it).
- **Wake the computer to run this task** (Conditions tab). Without it, a sleeping host
  takes the watchdog down with everything else.
- **Restart the task if it fails** (Settings tab), plus *Stop the task if it runs longer
  than* set sanely.

**Verify.** Kill the orchestrator process deliberately and confirm you actually get paged
within one watchdog interval. An untested dead-man's switch is not a dead-man's switch.

**Rollback.** `schtasks /Delete /TN "MediaSystemWatchdog" /F`.

## 6.2 External dead-man heartbeat `[NEW]`

**Why.** 6.1 pages you *from the machine that just died*. If the host sleeps, loses
power, or loses its network, the watchdog is as silent as the thing it watches. This is a
single Windows desktop running the whole system — the host is the availability risk, not
the process.

**Do.** Have the watchdog (or the orchestrator) ping an external dead-man service on a
schedule — healthchecks.io, Better Stack, or any cron-monitor that alerts on *absence*.
Alert destination must not depend on the host (phone push, email).

**Verify.** Disconnect the machine's network for longer than the grace period and
confirm the external service alerts you.

**Rollback.** Delete the check. You are back to local-only paging.

---

# STAGE 7 — Channel activation

## 7.1 Facebook page CTA button `[REVISED §3]`

**Prerequisites.** 1.2 (the literal URL exists) and ideally 0.4 (branded domain).

**Do.** Set the page's primary CTA to **Play Game**, pointed at the page-CTA URL from
1.2. The guide's "Primary CTA Alignment" item. No code can set a page button.

**Verify.** Tap the button from a phone that has never opened the link; confirm a click
row lands with source `fb_page_cta`, and that it lands on the store listing.

**Rollback.** Change the button target to the plain store listing.

## 7.2 Meta social-casino policy check — BEFORE 7.3 `[NEW]`

**Why.** Meta applies restrictions to social-casino and card-game advertising — targeting
and age constraints, and in some cases prior written permission — even for games with no
real-money play. Building campaigns first and discovering this at review is wasted work,
and repeated rejections are not free reputationally on an ad account.

**Do.** Confirm GRS's ad category classification and any restriction that applies to a
US 45+ audience. Record the finding here.

**Verify.** A single small test campaign is approved and delivering before you build the
full structure.

**Rollback.** N/A.

## 7.3 Paid campaigns `[REVISED §3]`

**Prerequisites.** 0.1, 7.2, and **1.1** — boosts without the flag contaminate the
learning loop.

**Do.** Manual in Meta Ads Manager: 60% page-growth / 40% post-amplification. The
dashboard surfaces boost candidates (posts ≥6% engagement rate at 24–72h).

**Three things the original left undefined `[NEW]`:**
- **The 0.15–0.25 band.** `CPL < $0.15` scale, `> $0.25` pause — the middle was
  unspecified. Define it: **$0.15–$0.25 = hold at current spend, do not scale, observe.**
- **Realism check on `< $0.15`.** For US women 45+, page-like CPL under $0.15 is
  optimistic; that number reads as lifted from a guide written for cheaper geos. Run a
  week and set the thresholds from your own observed distribution rather than defending
  an inherited number.
- **Budget cap and record-keeping.** A daily/weekly cap you set in advance, and **every
  boost recorded via 1.1's flag** (`boosted_at`, `boost_spend`) at the moment you place
  it. The flag is worthless if the operator forgets to write it.

**Verify.** Spend matches the cap; every boosted post has a flag row; the learning loop's
input set provably excludes them (4.3's verify).

**Rollback.** Pause campaigns. Boost flags stay — they are historical record, do not
delete them.

## 7.4 Seed the Facebook competitor pages `[ORIG §8]`

**Prerequisite.** 0.3 decided as Option B. Under Option A, skip this.

**Do.** Add `competitors` rows carrying `{"platform": "facebook", "handle":
"GinRummyPlus"}` and the others (`facebook.com/GinRummyPlus`, `facebook.com/rummyplus`,
etc. — verified in `ginrummysuper.yaml`). The sweep only queues jobs for competitors
seeded with a Facebook handle.

`[CC answer 8: there is NO competitors DB table — they live in ginrummysuper.yaml / the research file. FB pages: facebook.com/GinRummyPlus, facebook.com/rummyplus. This is "confirm scraper targets", not an INSERT, until Phase 4.]`

**Verify.** The sweep queues one job per seeded handle and — with the proxy configured —
produces rows. Without the proxy it refuses, by design.

**Rollback.** Delete the rows; the lane goes quiet.

## 7.5 Own-post comment replies — go live `[REVISED §9]`

**Prerequisites.** 0.1 (`pages_manage_engagement` live), 1.5 (dry-run + kill switch),
and **72 hours of dry-run log you have personally read**.

**Why.** The ingestion path and reply logic are built and scheduled (polls ~every 12
min, REQ-003-clean — our posts only), but the live comment SOURCE and reply TRANSPORT are
placeholders that fail loud-and-empty. Flagged ask-first in `community/ports.py` because
both are paid/audited surfaces.

**Do.** Wire one transport — Zernio's bundled inbox, or the Meta Graph API comments edge
for the page. Then flip `comment_reply_mode: live`, with the per-hour cap low for the
first day.

**Verify.** First live day: every sent reply is in the sent-log, none went to a
negative-sentiment or blocklisted comment, no comment got two replies, and you read all
of them. The kill switch has been tested at least once.

**Rollback.** Kill switch → `dry_run`. Posted replies cannot be unposted; delete manually
if needed.

## 7.6 TikTok channel activation `[ORIG §6]`

**Prerequisite.** 0.2 approved, and Facebook green through 7.5 (see the priority note in
0.2).

**Verify.** One real post publishes and is scored on the same path as Facebook posts.

**Rollback.** Disable the channel in config.

---

# Credentials and secrets `[NEW]`

Consolidated from across the original file, which never listed them.
`[CC answer 10: these are machine-scoped STORE keys, not env vars — supabase_db_url, zernio_api_key, telegram_bot_token/telegram_chat_id, research_proxy_url, youtube_api_key, higgsfield_api_key, tiktok_client_key/secret. Meta/Singular/Vercel/heartbeat are not wired yet.]`

| Credential | Used by | Env / config key | Needs review? | Status |
|---|---|---|---|---|
| Meta page access token (long-lived) | publishing, comments, insights | `<TBD>` | yes — 0.1 | ☐ |
| Meta app ID / secret | all Graph calls | `<TBD>` | — | ☐ |
| Meta ad account ID | 7.3 reporting | `<TBD>` | `ads_read`/`ads_management` | ☐ |
| Singular API key | 5.1 install attribution | `<TBD>` | no | ☐ |
| Higgsfield API key | generation | `<TBD>` | no | ☐ |
| Scrape proxy endpoint + creds | 7.4 | `<TBD>` | no (but see 0.3) | ☐ |
| TikTok client key / secret | 7.6 | `<TBD>` | yes — 0.2 | ☐ |
| Zernio API key (if that transport) | 7.5 | `<TBD>` | vendor-dependent | ☐ |
| Vercel token / domain config | 0.4 | `<TBD>` | no | ☐ |
| Watchdog alert channel (push/email) | 6.1, 6.2 | `<TBD>` | no | ☐ |
| External heartbeat check URL | 6.2 | `<TBD>` | no | ☐ |
| DB connection string | everything | `<TBD>` | no | ☐ |

Rule: none of these belong in `config/invariants.yaml` — that file is governance values,
human-edited, and in git.

---

# Cost and lead time `[NEW]`

| Item | Cost | Lead time | Recurring? |
|---|---|---|---|
| Meta App Review (0.1) | $0 | days–weeks | no |
| TikTok dev app + audit (0.2) | $0 | days–weeks | no |
| Scrape proxy (0.3, Option B) | `<TBD>`/mo | hours | yes |
| Branded domain (0.4) | ~$10–40/yr | hours | yes |
| Ad spend (7.3) | operator-set cap | immediate | yes |
| Higgsfield credits (4.x) | UNMEASURED (CC answer 5) | — | yes |
| External heartbeat (6.2) | $0–10/mo | minutes | yes |

The two zero-cost items have the longest lead times. That is why they are Stage 0.

---

# Global rollback — return to the 2026-09-11 state

In order:

1. Set `research_trigger_enabled`, `strategy_trigger_enabled`, `learning_trigger_enabled`
   back to `false`. Restart if 1.3 says restart is needed.
2. Review and revert any playbook rule the learning loop wrote (4.3 rollback). **This is
   the step that flag-flipping does not cover.**
3. `git revert` the Stage 2 ratification commit → all governance getters return to
   REFUSING, the designed safe state.
4. `git revert` the Stage 3 test-reconcile commit → tests red again, harmless.
5. `comment_reply_mode: dry_run` (7.5). Already-posted replies must be deleted by hand.
6. Pause ad campaigns (7.3). Keep boost flags.
7. Clear the proxy key (0.3) → scrape lane refuses.
8. Leave the old Vercel host live regardless (0.4) — never a rollback candidate.
9. `schtasks /Delete /TN "MediaSystemWatchdog" /F` only if the watchdog itself is the
   problem; it is otherwise safe to leave running.

Irreversible, so gate accordingly: posted comment replies, ad spend, playbook rules
written from contaminated data, and anything published to the page.

---

# Open questions for Claude Code

Consolidated `[TBD→CC]` items. Each one blocks a step above.

1. Does the invariants hot reload cover *all* keys, or only governance getters and not
   the `*_trigger_enabled` flags? (1.3 — determines whether Stage 4 restarts.)
2. What is the config validation command's name and does it exist yet? (1.4)
3. What is the observed or designed `breakout_rate`? (Note A — sets the halfwidth.)
4. Query for "how many posts have matured `post_scores` right now". (4.0)
5. Credits/$ per full cycle, and is there a daily spend cap mechanism? (4.0)
6. Log location and the exact string that proves a cadence registered / fired /
   completed. (4.x Verify)
7. The literal `schtasks` command from `ops/watchdog.py`. (6.1)
8. The exact insert/CLI for `competitors` rows, plus the full handle list from
   `ginrummysuper.yaml`. (7.4)
9. Which config key holds the scrape proxy, and in what format? (0.3)
10. Env-var names for every row of the credentials table.
11. Does `test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk` handle an
    **empty** null-key inventory? Stage 2 may set every remaining null. (Stage 3)
12. Exact failing node IDs on `main` today, so Stage 3 has a measurable before/after.

---

# Change log vs `OPERATOR-ACTIONS-2026-09-11.md`

**Re-ordered.** Original order was 1 (config) → 2 (cadences+restart) → 3–9. New order
puts the four lead-time/paid items first (Stage 0), code blockers second (Stage 1), then
config, then tests, then a staged rollout. Reason: every multi-day item was last, and the
riskiest irreversible action was third.

**Mapping.** §1 → Stage 2. §1b → Stage 3 (+5.2 for the part that is not a test edit).
§2 → Stage 4, split into 4.0/4.1/4.2/4.3. §3 → 0.1 + 7.1 + 7.2 + 7.3. §4 → 0.4.
§5 → 5.1. §6 → 0.2 + 7.6. §7 → 6.1 (+6.2). §8 → 0.3 + 7.4. §9 → 0.1 + 1.5 + 7.5.

**Five blockers added (Stage 1).** Boost contamination of the learning signal (1.1);
missing page-level CTA URL (1.2); hot-reload/restart contradiction (1.3); no config
validation (1.4); no comment dry-run or kill switch (1.5).

**Four governance values changed, with reasoning in Stage 2.**
`breakout_rate.target_halfwidth` 0.1→0.04; `pooling_shrinkage_k` 10→20;
`pairwise_correlation_ceiling` 0.3→0.15; `autonomy_graduation.min_cycles` 20→40.
The other eight are unchanged.

**One responsibility reassigned.** Stage 3's ~15 test reconciliations move from the
operator to Claude Code as one reviewable commit that the operator ratifies. Reasoning in
Stage 3.

**One test method corrected.** 5.1 replaces an immediate check with a four-checkpoint
chain at +0/+0/+24h/+48h, because attribution lag made the original test a guaranteed
false negative.

**Risks named that the original did not.** Facebook scrape ToS exposure to the page and
ad account (0.3); Meta social-casino ad policy (7.2); single-host availability and the
watchdog's own blind spot (6.2); undefined CPL 0.15–0.25 band and an unrealistic
`< $0.15` target for US 45+ (7.3); old redirector host must live forever (0.4).

**Structure added.** Status board; Why/Do/Verify/Rollback on every action; credentials
table; cost and lead-time table; global rollback sequence; open-questions list.

**Removed.** Nothing.

---

# Claude Code answers — 2026-09-12

All 12 consolidated questions, grounded in the repo as it stands after the Stage 1
code commits (1.1, 1.2, 1.4, 1.5 are built; 1.3 is this answer). Two items cannot be
filled with a number without live verification or data that does not exist yet — they
are marked **OPEN** with the reason, not guessed, because inventing a governance number
is the exact `[M]`-into-fact failure CLAUDE.md names as this project's most likely death.

### 1. Hot-reload vs restart (1.3) — ANSWERED

Editing `config/invariants.yaml` takes effect **without a restart for every governance
getter**, and **requires a restart for the five `*_trigger_enabled` cadence flags**.

- **Hot-reloads (no restart):** all governance values — `spend_cap_usd`,
  `pooling_shrinkage_k`, `playbook_rule_threshold`, `competitor_median_min_n`,
  `pairwise_correlation_ceiling`, the evidence thresholds, `autonomy_graduation.*`,
  `persona_*`, etc. The spend-guard chokepoint calls `get_spend_cap(refresh=True)` at
  **every stage launch** (`db/spend_guard`), and `load_invariants(refresh=True)`
  repopulates the single process-wide cache — so every other getter consulted later in
  that stage reads the edit too. A 3am edit is live at the next stage launch.
- **Needs `nssm restart MediaSystemOrchestrator`:** `generation_trigger_enabled`,
  `publish_trigger_enabled`, `research_trigger_enabled`, `strategy_trigger_enabled`,
  `learning_trigger_enabled`. These are read **once**, at `orchestrator/scheduler.py::
  build_scheduler`, to decide whether to `add_job`. Registration is made once; flipping
  a flag changes nothing until the scheduler is rebuilt. (Note: **five** flags, not the
  four some docs say.)
- **The Stage 1.5 comment-reply controls also hot-reload:** `comment_replies.enabled`,
  `.mode`, `.hourly_cap` are read with `refresh=True` on **every comment-poll tick**, so
  the kill switch takes effect on the next tick, no restart.

So §2's "restart because the config is cached in-process" is **only** true if you changed
a `*_trigger_enabled` flag. Stage 4 turns those flags on, so Stage 4 **does** need the
restart — but a later governance tweak (Stage 2's values, a cap change) does not.

### 2. Config validation command (1.4) — ANSWERED

`python -m ops.validate_invariants` (built, committed `ac3305a`). Loads the YAML (fails
loudly on a parse error), runs every governance getter, prints `key -> value -> type`, and
exits non-zero listing any getter still refusing. Baseline on today's `main`: **5 set, 13
refusing** (run it before Stage 2 to capture your own baseline; that is the pre-edit
snapshot the Verify step wants).

### 3. Observed/designed `breakout_rate` (Note A) — OPEN (no data)

There is **no observed breakout rate**: `SELECT count(*) FROM post_scores WHERE
matured_at IS NOT NULL` returns **0** today (8 published, none matured past the 3-day IG/FB
window yet; cold start, confirmed 2026-09-12). A designed prior cannot be pulled from a
primary source either — "breakout" thresholds in the wild are `[F]`/`[M]`. Recommendation:
keep `breakout_rate.target` **unset** until the first cohort matures (~2–3 weeks), and set
`target_halfwidth: 0.04` now only as the *precision* you will require of that estimate once
it exists (Note A's own framing). Do not seed a target rate from nothing.

### 4. Matured-`post_scores` query (4.0) — ANSWERED

```sql
SELECT count(*) AS matured FROM post_scores WHERE matured_at IS NOT NULL;
-- today: 0.  (SELECT count(*) FROM post_scores => 0 as well; nothing scored yet.)
```
Because the answer is **near zero, defer 4.3 (learning) regardless of 1.1** — the loop has
nothing to learn from, and with `pooling_shrinkage_k: 20` / `competitor_prior_weight: 3`
its first outputs are prior-driven *by design*. This matches the standing
`cold-start-learning` note: weeks, not days.

### 5. Credits/$ per cycle + daily cap (4.0) — PARTIALLY OPEN

- **Daily-cap mechanism: it exists.** REQ-009's spend cap is `(spend_cap_usd,
  spend_cap_window_days)` — currently **$300 / 7 days** (≈$43/day). A true daily cap is
  `spend_cap_window_days: 1` with a chosen `spend_cap_usd`. The credit->USD rate getter is
  set: `higgsfield_credit_usd_rate = 0.033` ($/credit), and `higgsfield_credit_reserve_floor
  = 300` credits (≈$10 held back). Every LLM/generation call is ledgered to `cost_ledger`;
  the guard refuses a stage launch once the rolling sum hits the cap.
- **Credits/$ per *cycle*: OPEN.** No cycle has run generation against the live Higgsfield
  **Studio** (MCP/CLI) product, so per-cycle credit consumption is **unmeasured**. SPIKE-001
  confirmed tier pricing (Plus floor, 1,200 credits/mo), not per-cycle burn, and CLAUDE.md
  deviation 5 forbids pinning a per-model number from memory. **Action before 4.1:** set
  `spend_cap_window_days: 1` and a conservative `spend_cap_usd` (e.g. $15–20/day) so the
  first real cycles self-meter; read the actual burn off `cost_ledger` and raise it once
  measured. Set the cap *before* turning generation to a third cadence.

### 6. Log location + the string that proves a cadence fired (4.x Verify) — ANSWERED

- **Durable proof (use this):** the `events` table, not a log file. A fired+finished
  cadence writes `stage.completed` (with `stage_name`); a failure writes `stage.failed`
  with a dead-letter row (`orchestrator/state_machine.py`). Query:
  ```sql
  SELECT id, category, detail->>'stage_name' AS stage, created_at
    FROM events WHERE category IN ('stage.completed','stage.failed')
    ORDER BY id DESC LIMIT 20;
  ```
- **Registration proof:** at `build_scheduler`, APScheduler registers jobs with ids
  `trigger:generation`, `trigger:publish`, `trigger:research`, `trigger:strategy`,
  `trigger:learning` (and `scheduler.catchup_fired` for a catch-up run). A flag left false
  means no job with that id — absence is the proof it did not register.
- **Text logs:** `orchestrator/main.py` uses `logging.basicConfig` to stdout/stderr; under
  the NSSM service those are redirected to `logs\service.log` (AppStdout/AppStderr; see
  `ops/verify_service_secret.py`). Interactive runs print to the console.

### 7. The literal watchdog `schtasks` command (6.1) — ANSWERED (verbatim from `ops/watchdog.py`)

```
schtasks /Create /TN "MediaSystemWatchdog" /RU SYSTEM /SC MINUTE /MO 30 ^
  /TR "cmd /c cd /d C:\Users\dangh\Projects\media && .venv\Scripts\python.exe -m ops.watchdog"
```
Verify: `schtasks /Query /TN MediaSystemWatchdog`. Remove: `schtasks /Delete /TN
MediaSystemWatchdog /F`. Runs as SYSTEM because the secret store is ACLed to
SYSTEM/Administrators/operator (deviation 3) and it must run with nobody logged in. Must be
created from an **elevated** prompt.

### 8. Competitor seeding INSERT + handle list (7.4) — PARTIAL (no `competitors` table yet)

There is **no `competitors` DB table** — competitors live in `config/assets/
ginrummysuper.yaml` (`competitors:` block) and the full researched list is in
`.planning/research/competitors-ginrummysuper.md`. The scraper (Phase 4) is the consumer,
and it is not built (SPIKE-003: `nodriver` needs the one-line encoding patch first). So 7.4
is **not an INSERT today**; it is "confirm the Facebook handles the scraper will target."
The Facebook competitor pages already recorded in the asset file:
- `facebook.com/GinRummyPlus` (Zynga's Gin Rummy Plus — the closest direct rival)
- `facebook.com/rummyplus`
Instagram competitor handles: `@ginrummystars` (only direct gin-rummy IG competitor),
`@solitaire_cash`, `@skipbo_mobile`, plus `@mobilityware` (company). The ~15-product
extended list with primary-source citations is in the research file above — pull the
Facebook handles from there when the scraper lands; do not retype them here.

### 9. Scrape-proxy config key + format (0.3) — ANSWERED

It is **not a YAML key** — it is a **machine-scoped secret** named **`research_proxy_url`**,
read via `get_secret("research_proxy_url")` in `research/scrape_ingest.py` and
`research/trends.py`. Format: a full proxy URL, `scheme://user:pass@host:port` (e.g.
`http://user:pass@gw.example.com:8080`). Set it with the secrets CLI into
`C:\ProgramData\media-system`, never in a file under the repo.

### 10. Secret key names for the credentials table — ANSWERED (store keys, not env vars)

Secrets are **machine-scoped store entries** (deviation 3), not env vars. Wired key names:

| Credential | Store key (`get_secret(...)`) | Wired? |
|---|---|---|
| DB connection string | `supabase_db_url` | yes |
| Zernio API key | `zernio_api_key` | yes |
| Telegram bot token | `telegram_bot_token` | yes |
| Telegram chat id | `telegram_chat_id` | yes |
| Scrape proxy | `research_proxy_url` | yes (set when 0.3 decided) |
| YouTube data key | `youtube_api_key` | yes (trends) |
| Higgsfield | `higgsfield_api_key` | yes (key); CLI auth is a file (deviation 5) |
| TikTok client key / secret | `tiktok_client_key` / `tiktok_client_secret` | yes |

**Not wired yet (no `get_secret` call exists — connector deferred behind its port):** Meta
page access token, Meta app id/secret, Meta ad account id, Singular API key, Vercel
token/domain, external heartbeat URL. These stay `<TBD>` until their Phase builds the
adapter; pick the key name at that point and this table grows a row.

### 11. Empty null-key inventory (Stage 3) — ANSWERED (prepared in the Stage 3 commit)

`test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk` has almost certainly
never run against an empty inventory. The Stage 3 commit handles it explicitly (the
cross-check compares against whatever is genuinely null on disk, and an empty expected set
is a valid, asserted case). Detail lands with that commit — it must **not** be merged until
after your Stage 2 edits, because what is "still null" is exactly what Stage 2 changes.

### 12. Exact failing node IDs on `main` today (Stage 3) — delivered with the Stage 3 commit

Captured as the measurable before/after baseline in the Stage 3 preparation, run as
targeted batches (the full suite hangs on lingering DB advisory locks if interrupted, so
it is run per-file, not in one process). The list of pre-existing failures — separated from
this session's regressions — ships in that commit's message so the before/after is auditable.
