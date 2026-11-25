# PLAN: Cross-brand pooling of hooks and topics through label families

Operator decision, 2026-11-24: "Should brands share what they learn about hooks and topics? **yes**".
Status: **APPROVED 2026-11-25** (operator: "1 yes, 2 0.5, 3 yes, 4 report only for the first month, 5 yes").
The §6 maps as drafted; `pooling_family_factor` 0.5; own siblings pool; coherence report-only until
~2026-12-25; fix the hook-clip leak.

## 0. Verified current state (code and DB read 2026-11-25)

Partial pooling across brands **already exists** (PLAN-per-brand-learning.md, live since 2026-10-26).
`learning.posteriors.read_pooled_posterior` gives each brand a prior made from the OTHER brands'
evidence for the **same (attribute, value)**. The prior is leave-one-out, capped at
`pooling_shrinkage_k` = 20 pseudo-observations, at full weight within a genre and at
`pooling_cross_genre_factor` = 0.25 across genres. Borrowed mass lives only in `prior_alpha/beta`
and never counts toward `n_obs`. That is what keeps REQ-005/006 honest.

**It does almost nothing for hooks and topics, because it pools on exact labels and the labels
almost never match.** Measured from `posteriors` (scope `asset`) today:

| attribute     | distinct labels, 6 brands | labels held by >1 brand | median own n per label |
|---------------|---------------------------|-------------------------|------------------------|
| hook_type     | 39                        | 6                       | 4.5                    |
| topic_cluster | 46                        | **1**                   | 5                      |
| cta_type      | 13                        | 8                       | 15.5                   |
| format        | 6                         | 5                       | 11.5                   |
| time_block    | 12                        | 9                       | 11                     |

Why the labels sprawl: the SMM agent **invents** each channel's vocabulary every strategy cycle
(`agents/hypotheses.py::ChannelVocabulary`). It writes `question`, `question_first`,
`challenge_question`, `position_question`, `choice_question` and `memory_question` for what is
plausibly one idea, and pooling treats them as six unrelated things. A static synonym map would go
stale the first time the SMM coins a new label.

Who reads the pooled numbers today:
- `exploit_tilt_shares` uses them to RANK levels. Who is ELIGIBLE to be tilted toward is still
  decided on the brand's OWN evidence (REQ-005).
- `refresh_brand_playbook` uses them for the brand playbook entries.
- `creative_intel` and `brand_beliefs` carry those entries into prompts.
- `ConfidenceBandit` reads the brand's OWN `n_obs` only (T-06-11). This plan does not change that.

## 1. The idea

Give every hook and topic label a **family** from a short, fixed list. When a brand's prior is
built for `hook_type = challenge_question`, it can also borrow from other labels in the same
family, both other brands' (`question`, `question_first`) and its own siblings. That borrowing
is discounted by a new pinned factor and stays inside the same `k` = 20 cap.

**The claim "labels in one family perform alike" is `[M]`. It is a prior the system tests, not a
fact.** That shapes everything below. The discount is a pinned governance number, family borrowing
never counts as own evidence, and the system measures whether each family actually holds together
(§4.5).

## 2. Design choices (recommendations)

1. **The agent that invents a label declares its family.** Two optional maps go on
   `ChannelVocabulary`: `hook_family: {label: family}` and `topic_family: {label: family}`. The
   values must come from a CLOSED list in `config/learning_families.yaml`. This is the same
   pattern as `format_lanes` and `time_block_hour`. The maps default to `{}`, so stored strategies
   written before this change still validate. When a map is present, the validator requires it to
   cover the vocabulary exactly.
2. **Store the label→family assignment in one table**, migration 041:
   `attribute_families(asset_id, attribute, value, family, source, set_at)`, with
   `source` ∈ {`smm`, `operator_backfill`}. The strategy stage writes it when it accepts a
   vocabulary. Historical labels are seeded once from the operator-reviewed tables in §6.
   Pooling reads only this table. There are no two sources to keep in sync.
3. **Pool at READ time, store nothing pooled.** This is the current design's rule. The fold, the
   `posteriors` rows and `audit_hierarchy` do not change. Turning the feature off is
   `pooling_family_factor: 0`, and a test proves that reproduces today's numbers exactly.
4. **Fail closed.** A label with no family borrows exact-label only, exactly as today, and raises a
   `learning.unmapped_label` health finding so the map does not rot silently.
5. **No re-score is needed.** Scores and stored beliefs are untouched. The next learning-stage
   run refreshes the brand playbook through the new reader.

## 3. Pooling math (extends `read_pooled_posterior`)

Today, for brand `a` and label `v`, the other brands' exact-label evidence is split into
within-genre (s_w, f_w, n_w) and cross-genre (s_c, f_c, n_c), with
`m_within = min(k, n_w)` and `m_cross = ρ_g · min(k − m_within, n_c)`.

Added: **family evidence** for label `v` in family `F`. That is the evidence on every OTHER label
`v' ∈ F` (v' ≠ v), from all brands **including `a` itself**, split by genre the same way (`a`
counts as within its own genre), to give `(s_fw, f_fw, n_fw)` and `(s_fc, f_fc, n_fc)`.

```
budget   = k − m_within − m_cross                     # exact-label borrowing keeps priority
m_fam_w  = ρ_f       · min(budget, n_fw)
m_fam_c  = ρ_f · ρ_g · min(budget − m_fam_w/ρ_f, n_fc)   (0 when ρ_f = 0)
m        = m_within + m_cross + m_fam_w + m_fam_c   ≤ k  # the cap never grows
p        = weighted mean of the four group means, each (pa + s)/(pa + pb + n)
prior    = 1 + m·p , 1 + m·(1 − p)
```

`ρ_f` = `pooling_family_factor`, new and pinned. **Proposed 0.5, an `[M]` prior.** A family
neighbour is weaker evidence than the same label from a same-genre brand, which gets weight 1.
Cross-genre family evidence is discounted twice (ρ_f · ρ_g = 0.125).

Properties the tests must prove:
- `ρ_f = 0` gives output byte-identical to today's reader.
- `m ≤ k` always, so family breadth cannot inflate confidence.
- `n_obs` remains the brand's own count. `own_evidence(pooled)` is unchanged, so REQ-005
  eligibility and REQ-006 validation ("both": pooled AND own-only must clear) see no borrowed data.
- Borrowing from a brand's own sibling labels never counts as own evidence for `v`.

## 4. Build steps

1. **Families config.** `config/learning_families.yaml` holds the closed family lists for
   `hook_type` and `topic_cluster`, each family with a one-line definition. The SMM prompt cites
   the definitions. `learning/families.py` loads it, and `genres.py` is the pattern to follow.
2. **Schema.** Add `hook_family`/`topic_family` to `ChannelVocabulary`, validated against the
   closed list, defaulting to `{}`. Update the SMM vocabulary prompt in the static-first block, so
   prompt caching still holds. This adds no new LLM call; it is a few more output tokens on a call
   that already happens.
3. **Migration 041 plus seed.** Create the `attribute_families` table, then seed it from §6 once
   the operator approves. A test checks that every `(asset, attribute, value)` row in
   `posteriors` for hook/topic is either mapped or explicitly listed as unmapped.
4. **Reader.** Extend `read_pooled_posterior` per §3. `PooledPosterior` gains `m_family`,
   `n_family` and `family`, so the playbook can say where borrowed weight came from (REQ-006: the
   posterior, CI, n AND the borrowed weight travel together).
5. **Measurement of the `[M]` claim.** The learning stage output gets a per-family coherence
   report: member labels' own-only means and 90% CIs, flagging a family whose members with
   own n ≥ 10 have non-overlapping intervals (`learning.family_incoherent`). **Report-only in v1.**
   Automatically dropping a family is a later decision, made on this data.
6. **Governance.** Add `pooling_family_factor` to `config/invariants.yaml`, pinned in
   `tests/test_governance_baseline.py`. It is fail-closed: null raises, like `pooling_shrinkage_k`.
7. **Health.** Add a `learning.unmapped_label` finding, at most once per label.
8. **Before/after dry run.** `ops/family_pooling_preview.py` prints, per brand, the pooled mean
   and borrowed weight for every hook/topic label with ρ_f = 0 against the proposed value. The
   operator sees how much the numbers move before the factor is switched on.

## 5. What this will and will not change (honest expectations)

- **Changes now:** the brand playbook entries, and therefore `/creative-intel` and the prompt
  guidance. These are the numbers a brand's copywriter and art director are shown. A brand with
  5 posts on `challenge_question` is no longer guessing from nothing; it borrows from 100+ posts
  on question hooks across brands.
- **Changes later:** the exploit tilt RANKING among levels that have already cleared REQ-005 on
  their own evidence. Today no brand has two eligible levels in one column, so the tilt stays inert
  until own evidence accrues. That is deliberate and not altered here.
- **Does not change:** what counts as evidence (own posts only), the 20-observation cap, the
  bandit's exploration order, the exploration floor (REQ-012), or anything about scoring.
- **Cost:** no new paid calls and no re-score.

## 6. For the operator to review: the draft family maps

These are drafted by reading the labels. **They are a judgement, not data.** Correct anything that
looks wrong. A label marked `—` gets no family and borrows exact-label only.

### Hook families

| family | definition | labels (brand) |
|---|---|---|
| question | opens by asking the viewer something | question (GRS, Blitzmate, E4, ClickBid), question_first, choice_question, memory_question (Oliver), challenge_question, letter_set_question (WM), position_question (Blitzmate), position_prompt (E4) |
| scenario | sets up a situation or story beat | scenario_setup (GRS, WM, Oliver), callback (GRS), task_line (Blitzmate) |
| reaction | opens on an emotional reaction | reaction (GRS, WM), shock_reaction (GRS) |
| teach | gives a tip, rule or principle | tip, tip_statement, myth_bust (GRS), one_principle (E4) |
| how_it_works | explains a mechanic or process step | process_step (GRS, ClickBid), process_fact, mechanic_step (ClickBid) |
| statement | plain declarative opener | plain_statement (E4, ClickBid), statement_first, round_outcome_statement (Oliver, WM), word_choice_statement (WM) |
| reassure | names a worry or sets honest expectations | reassurance, common_worry, parent_note (E4), expectation_setting, honest_scale_line (ClickBid) |
| game_moment | opens on a live in-game moment | letter_set_open, word_reveal, opponent_move (WM), clock_beat, real_opponents_open (Blitzmate), position_on_board (E4), phone_close_up_tap (GRS) |
| — | **not hook types:** hook-clip names that leaked into the column with n = 0 | cozy_coffee_morning, dog_reaction, cat_peekaboo (GRS). Separate cleanup, see §7 |

### Topic families

| family | definition | labels (brand) |
|---|---|---|
| learn | getting better at the game | rules_strategy, play_smarter, how_to_play_basics, rules_education (GRS), skill (Blitzmate), chess_learning, learn_one_thing, calm_puzzles (E4), letter_set_craft (WM), discard_choice (Oliver) |
| compete | playing against someone | challenge_a_friend, speed_chess_moments (Blitzmate), duel_round, single_round_duel, letter_set_word_choice (WM), knock_vs_gin_debate (Oliver) |
| progress | collections, albums, completion | collections (GRS), album_and_map, sticker_album_or_leaderboard_progress (WM), collections_guide, collection_completion, card_hunt_moment, card_hunt_guide, missions_guide (Oliver) |
| trust | fairness, transparency, proof | transparency (WM, ClickBid), honest_scale, proof (ClickBid), fair_play_and_server_clock (Blitzmate) |
| belonging | culture, memory, community, "this is for you" | card_culture, table_talk, community_moment (GRS), kitchen_table_memory, who_taught_you (Oliver), adults_can_learn, no_shame_learning, for_parents (E4) |
| whats_new | features, events, offers | whats_on, feature_highlight (GRS), evergreen_feature_note, always_on_vip_features, vip_store_tip, oliver_weekly_note, super_gin_moment (Oliver) |
| trivia | facts about the game | game_trivia (GRS), card_trivia (Oliver) |
| how_it_works | the product mechanic itself | the_mechanic (ClickBid) |

ClickBid is a different kind of product from the five games. It has no `learning_genre` today, so
everything it borrows, and everything borrowed from it, is already discounted as cross-genre.

## 7. Open questions for the operator

1. **The maps in §6:** approve, or correct them.
2. **`pooling_family_factor`:** 0.5, as proposed? Higher borrows more from neighbours; 0 is off.
3. **Own sibling labels:** should a brand borrow from its own similar labels (GRS `tip` ↔
   `tip_statement`)? Recommended yes. It is the same audience, and it counts as prior, never as
   evidence.
4. **Incoherent families:** report-only for the first month (recommended), or drop them from
   pooling automatically?
5. **Separate small cleanup:** three GRS hook-clip names (`cozy_coffee_morning`, `dog_reaction`,
   `cat_peekaboo`, all n = 0) were written as `hook_type` values. Fix the writer so it stops
   doing that? Recommended yes.

## 8. Tests (new: `tests/test_family_pooling.py`)

- ρ_f = 0 equals the current reader on a fixture with families present.
- `m ≤ k` across random fixtures (property test).
- A brand with 3 own posts on a new label borrows from family siblings; `n_obs` = 3, and
  `own_evidence` refuses on sufficiency even when the pooled mean exceeds 0.8.
- Cross-genre family weight = ρ_f · ρ_g.
- An unmapped label gives exactly today's numbers and one health finding.
- `ChannelVocabulary`: a family map must cover the vocabulary exactly, with values only from the
  closed list; an old stored strategy without maps still validates.
- Every hook/topic `posteriors` row is mapped or listed (seed completeness).
- The governance baseline pins `pooling_family_factor`.
- The coherence report flags a constructed incoherent family and passes a coherent one.

## 9. Rollout

1. Build steps 1–4 and 6–8 with `pooling_family_factor: 0`, so behaviour is identical. Run the
   full non-slow suite file by file.
2. Run the before/after preview (§4.8) and show it to the operator.
3. Operator sets the factor. Commit, restart, and the next weekly learning run refreshes the
   playbooks.
4. After about 4 weekly runs, read the coherence reports and decide on question 4.

## 10. Build notes (2026-11-25)

- **§7.5 had no live writer to fix.** All 14 items carrying hook-clip names as `hook_type`
  (`cozy_coffee_morning`, `dog_reaction`, `cat_peekaboo`, `card_flip_reveal`, `retro_tv_vhs`,
  `late_night_phone_glow`, `phone_close_up_tap`) came from the one-off manual GRS video schedule of
  2026-10-04, or from its 2026-10-07 regenerated clones (same template ids, attributes copied). No item
  since has one. Relabelling them would choose attributes after planning, which REQ-021 forbids, so they
  stay as recorded: mapped to NULL (no family) in the backfill, except `phone_close_up_tap` →
  `game_moment` as §6 approved.
- **REQ-006 accessor rule.** All `posteriors` reads go through `learning/posteriors.py`
  (`asset_belief_keys_for`, `family_member_own_counts`, `_family_borrowing`); `tests/test_playbook_writer.py`
  enforces it.
- **Preview on live data (factor 0.5):** 95 hook/topic beliefs, mean |change| 0.059, max 0.298; no label
  borrows more than 10 pseudo-observations; labels already filled by exact matches (Blitzmate `question`)
  are untouched.
