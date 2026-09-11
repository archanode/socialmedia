# The agent team — roles, functions, and how they fit together

Written 2026-09-11 in answer to the operator's question: does the team need
additional agents to hit the goals (installs, followers, engagement, autonomy,
continuous improvement), and does the whole team function together?

The roster of record is `agents/roster.py` (`ROSTER`); this file is the prose
map. If the two disagree, `roster.py` is authoritative — it OWNS the model
strings and the charters.

## The four goals, and which role owns each

| Goal | Owning roles |
|------|--------------|
| 1. Installs | CMO/SMM (strategy toward the north-star click sensor), Copywriter + Designer (the CTA and its placement), the publish path's first-comment link |
| 2. Followers | SMM (channel strategy), Video Producer (the follower-conversion format), Community Manager (the reason people follow back) |
| 3. Engagement | Copywriter (comment-provoking hooks), Art Director/Designer/Video Producer (the scroll-stopper), Community Manager (the first-hour replies) |
| 4. Autonomy | No agent — this is structural: the state machine, the hook-gated guards, graduation. Agents produce; the machinery runs unattended. |
| 5. Continuous improvement | Growth & Analytics (grades every post and agent), and the learning loop that feeds its posteriors back into CMO/SMM prompts |

Autonomy is deliberately not an agent's job. An agent that owned "keep running"
would be an agent that could decide to stop asking permission.

## The eight standing agents

Two tiers run on a cadence, and the cost model depends on keeping them there
(CLAUDE.md: cost scales with post-volume × agents if per-post work becomes
open-ended deliberation).

**Strategy tier — runs monthly (cascade) and weekly (calendar), NOT per post:**

1. **CMO** (`cmo`, Fable 5) — sets portfolio-level binding constraints: which
   platform leads, topic priorities, posts/week. Reads research findings and,
   since the loop-closure work, the playbook's validated posteriors. Output is
   constraints the whole cascade below is bound by, plus falsifiable hypotheses
   the schema enforces.

2. **SMM** (`smm`, Opus 5) — narrows the CMO's constraints to one channel,
   never widens them. Emits the `content_attributes` predicate that makes a
   strategy promotable, carries vocabulary forward month to month (continuity,
   so posteriors don't fragment), and reads the Facebook growth directives as
   binding tactical guidance for that channel.

**Execution tier — one bounded tactic per channel per cascade (monthly), NOT per post.** Each returns exactly ONE `TacticOutput` with an `owner_agent`, a
`target_kpi`, and an eval window — a mechanical change to the work, graded
against the agent's own scorecard:

3. **Copywriter** (`copywriter`, Opus 5) — how captions are written. Now
   receives the per-item hook/CTA/length attributes so the caption actually
   obeys what the learning loop will later credit it for.
4. **Art Director** (`art_director`, Opus 5) — still-image direction:
   composition, palette, subject, text-in-image policy. Also writes the
   sound-off caption lines a muted-video viewer reads.
5. **Designer** (`designer`, Opus 5) — how the words SIT on the picture:
   type, placement, legibility, brand-mark position. Added 2026-09-10 after a
   CTA the operator judged unreadable; legibility is its floor, not a
   preference.
6. **Video Producer** (`video_producer`, Opus 5) — motion: pacing, shot
   length, opening seconds, audio treatment.

**Measurement + community — the loop's senses and its one outbound voice:**

7. **Growth & Analytics** (`growth_analytics`, Opus 5) — the ONLY role that
   grades, and it never grades itself (REQ-007). Scores every post against
   external KPIs and critiques draft strategy for claims the data cannot bear.
8. **Community Manager** (`community_manager`, Opus 5) — replies to comments on
   OUR posts and nothing else (REQ-003, enforced structurally by the ingest
   port keying on our own publications). The first-hour-reply engagement lever.

Plus **Haiku 4.5** on all classification, tagging, moderation and the QA gates —
not roster agents, kept on their own constants.

## Do we need more agents? — Assessment

**No new per-post or per-cascade standing agent is warranted.** Adding one
multiplies cost by post volume for every role that runs in the execution tier,
and the eight roles already partition the content-production decision space
cleanly: strategy, copy, image content, image layout, motion, grading,
community. Scouts are ephemeral by design (spawned, not standing) and remain the
right shape for one-off research.

**One genuinely unowned decision domain exists: paid amplification.** The
operator's Facebook growth guide is half about a $200–300/month paid budget —
which post to boost, the 60/40 page-growth/amplification split, CPL/CPE
guardrails, when to pause a creative. Today no role owns it.

**The right home for it is Growth & Analytics, not a ninth agent** — for three
reasons that all point the same way:

1. **It must never spend.** REQ-009 caps model/generation spend in code; ad
   spend is executed by the operator in Meta Ads Manager. A paid role produces
   a *recommendation*, not an action, so it needs no new permission surface and
   no autonomy carve-out.
2. **Selecting a post to boost IS grading posts** — measuring which organic post
   cleared the engagement bar. That is precisely Growth's measurement domain,
   and REQ-007 already makes Growth the sole grader.
3. **A standing per-cascade agent would add monthly cost for a decision the
   operator performs by hand anyway.** A read-only surface costs nothing per
   post.

This is already half-built: the measurement layer now surfaces **boost
candidates** (posts at 24–72h clearing the guide's 6% engagement rate, tagged
`[M]`) on the dashboard as a manual-boost queue. The remaining step is to extend
Growth's charter with a monthly **paid-amplification advisory**: from measured
data, recommend the boost list, the budget split, and flag any creative over the
CPL cap — as advice the operator acts on, never spend the system makes. That is
a charter extension, not a new roster row.

## Does the team function together? — the data flow

The critical fix this session was that the team's outputs were **not** feeding
each other — a well-staffed team talking past itself:

- Research → Strategy was truncated to a 400-char stub (fixed: structured
  per-section findings).
- Strategy's assigned attributes never reached the Copywriter (fixed: attributes
  threaded into the copy prompt).
- Growth's grades terminated in tables nothing read — the playbook and
  posteriors had zero production readers (fixed: `render_for_agent_context`
  now feeds CMO and SMM prompts; the challenger producer gives promotion an
  actuator; the weekly calendar reads the strategy in force).
- Community Manager had no comment source at all (fixed: ingest port + poll).

With those seams connected, the flow closes:

```
Research (competitors, trends)
    → CMO (portfolio constraints + playbook posteriors)
        → SMM (channel strategy + content_attributes + FB directives)
            → Copywriter / Art Director / Designer / Video Producer (tactics, attribute-aware)
                → generation → QA gates → sandbox → publish (+ first-comment link)
                    → Community Manager (first-hour replies)
                    → metrics collection → Growth (scores every post + agent)
                        → posteriors → playbook → back into CMO/SMM next cycle
```

Growth grades the other seven (a per-agent scorecard link table is the honest
next step so all seven, not just Copywriter+SMM, accrue KPIs — noted as a
follow-up). The exploration floor (REQ-012) guarantees the loop keeps testing
combinations it isn't yet confident about, so "function together" includes
"keep disagreeing with themselves on purpose", which is what stops the team
converging prematurely onto whatever won last.
