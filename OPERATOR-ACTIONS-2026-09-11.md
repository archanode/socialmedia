# Operator actions — 2026-09-11 optimization run

Everything in this file needs YOUR hands: either because `config/invariants.yaml` is
HUMAN-EDITED ONLY (REQ-008 — the permission layer correctly refused this session's edits),
or because the action lives outside the repo (Facebook page settings, Vercel domain).

## 1. Governance values for `config/invariants.yaml` (unblocks the learning loop)

All 12 fail-closed nulls currently hold the learning loop, pooling, step-change detection,
competitor priors, playbook rules, the correlation audit and autonomy graduation in the
REFUSING state. The values below were chosen under your delegation this session; each is a
starting prior (`[M]` where marked), not a settled fact — move any of them at will.

Edit each key in place (the surrounding comment blocks explain every trade-off; consider
adding a dated note that you set them):

```yaml
evidence_thresholds:            # was {} — 0.9/0.1 is 06-RESEARCH's own proposed pair [M]
  percentile_rank:
    credible_level: 0.9
    target_halfwidth: 0.1
  composite_score:
    credible_level: 0.9
    target_halfwidth: 0.1
  breakout_rate:
    credible_level: 0.9
    target_halfwidth: 0.1

pooling_shrinkage_k: 10         # was null — trust own channel as much as platform parent
                                # at ~10 own observations (half of REQ-005's lower bound) [M]

step_change_freeze_cycles: 1    # was null — smallest window that freezes anything; a
                                # cold-start cohort cannot afford longer [M]

step_change_sensitivity: 4.0    # was null — 4.0 MADs ≈ 2.7σ; a noisy month must not
                                # freeze the only learning; a real break is unambiguous [M]

competitor_prior_weight: 3      # was null — weakest defensible seed: breaks Beta(1,1)
                                # symmetry, drowned out by ~10 real posts of our own [M]

account_tier_boundaries:        # was null — the file's own example shape, adopted as
  nano: 0                       # comparison-set bucketing constants only; no [F]
  micro: 1000                   # influencer-economics claims encoded
  mid: 50000
  macro: 500000
  mega: 1000000

playbook_rule_threshold: 0.80   # was null — REQ-006's "~80%" at its literal center

persona_tuning_requires_calibration: true   # was null — armed; still refuses until
                                            # matured post_scores exist to judge against

persona_calibration_improvement_threshold: 0.05  # was null — ≥0.05 MAE reduction on the
                                                 # [0,1] rank scale vs incumbent [M]

pairwise_correlation_ceiling: 0.3  # was null — Cramér's V drift alarm; design measures
                                   # 0.03–0.07, so ~4x headroom [M]

autonomy_graduation:            # was null×3 — 20 cycles = REQ-005's discipline applied
  min_cycles: 20                # to governance; 0.90 approval = "human said yes 9 in 10";
  pass_rate_threshold: 0.85     # 0.85 tolerates stochastic-gate false refusals
  approval_rate_threshold: 0.90
```

### 1b. Reconcile the governance-inventory tests (paired with §1)

`config/invariants.yaml` is guarded by a self-documenting test suite in
`tests/test_strategy_cycle.py` (the `NULL_KEY_REFUSALS` inventory,
`test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk`,
`test_each_null_keys_getter_refuses…`, `test_a_criterion_gated…`,
`test_the_calendar_stage_refuses_while_the_exploration_floor_is_null`,
`test_every_cycle_proof…`). By design, these go **red the moment an operator
sets a null governance key** — their failure messages literally say "this key
has been SET, re-read the entry." **Eight of them are red on `main` right now,
and were before this session** (proven: the test code and the config file were
both unchanged by this session's commits). They fired for the keys you set on
2026-09-08 (`exploration_floor`, `competitor_median_min_n`,
`higgsfield_credit_reserve_floor`) and for the Phase 7/8 keys the inventory
never learned (`autonomy_graduation.*`, `persona_*`), and were never reconciled.

Applying §1 sets the remaining null keys, which will fire these same tripwires
again — so reconcile them **in one pass with §1**, not before:
- Remove every key you set from the `NULL_KEY_REFUSALS` dict (when §1 is fully
  applied, the dict should be **empty** or nearly so).
- Update `CRITERION_EVIDENCE` entries 1 and 3: they carry a `not_proven` caveat
  saying REQ-012 is "built but not in force because exploration_floor is null" —
  now false, since the floor is 0.15. This is a Phase 5 verification judgment
  (does the set floor MEET the criterion?), which is why this session left it to
  you / `/gsd:verify-work` rather than editing the assertion to force it green.
- `test_the_calendar_stage_refuses_while_the_exploration_floor_is_null` must
  monkeypatch the floor to null (its premise — an unset floor on disk — no
  longer holds).

This session fixed only the two *unambiguous* stale counts these files carried
(the roster is eight agents now, so `AgentRole` and `critic_roles()` counts were
corrected), and left the governance-state reconciliation to travel with §1
because that is the coherent moment for it.

## 2. Turn the dark cadences on (same file)

```yaml
research_trigger_enabled: true   # was false — publish+generation already run on cadence;
                                 # research must feed them or every post ships from a static plan
strategy_trigger_enabled: true   # was false — its stated reason ("nothing consumes a
                                 # calendar") is obsolete: generation_trigger_enabled is true
learning_trigger_enabled: true   # was false — real posts now exist and mature; the
                                 # governance numbers the loop needs are set in §1
```

Then **restart the MediaSystemOrchestrator service** (the config is cached in-process).

## 3. Facebook page settings (from your viral guide — outside the repo)

- Set the page's primary CTA button to **Play Game**, pointed at the tracked redirector
  (`https://media-agency-ops.vercel.app/g/…` — or the branded domain from §4). This is the
  guide's "Primary CTA Alignment" item; no code can set a page button.
- Ad campaigns (60% page-growth / 40% post-amplification, CPL < $0.15, pause > $0.25):
  manual in Meta Ads Manager per the guide. The dashboard now surfaces **boost candidates**
  (posts ≥ 6% engagement rate at 24–72h) so you never guess which post to boost.

## 4. Branded short domain (blocks link trust, helps CTR)

The `/g/<uuid>` redirector still lives on `media-agency-ops.vercel.app` — an ops domain a
player has no reason to trust. Buy/attach a short branded domain (e.g. `ginrummy.super` /
`grsuper.app`-style) to the same Vercel project so caption links read as the game, not an
agency. One-line change in the attribution builder afterwards.

## 5. Prove the install sensor end to end (5 minutes)

The Singular bio link measured **zero** organic installs attributed in 180 days. The
five-minute test your asset file prescribes (`ginrummysuper.yaml`,
`north_star_metric` block): tap the `/g/` link on a phone, install, and check whether the
install shows up anywhere attributable. Until then, clicks are the honest north-star sensor
and installs remain a REQ-011 hypothesis.

## 6. TikTok (Phase 2.1) — still operator-gated

Registering a TikTok developer app + brand account is the only path to the TikTok channel;
nothing in the repo can do it. Unblocks Phase 2.1, which is otherwise built and mock-proven.

## 7. Register the external watchdog (one elevated command)

The new `ops/watchdog.py` is the dead-man's switch that pages you if the whole orchestrator
process (or its DB connection) dies — the one failure class that was previously silent. It
must run OUTSIDE the service it watches, so it needs a Windows Task Scheduler entry, run once
elevated. The exact `schtasks` command is in `ops/watchdog.py`'s module docstring. Until you
run it, a total service death is still silent.

## 8. Seed the Facebook competitor pages (DB rows) to turn on competitor research

The new Facebook competitor-scrape lane is built and the pages are known
(`facebook.com/GinRummyPlus`, `facebook.com/rummyplus`, etc. — verified in
`ginrummysuper.yaml`), but the sweep only queues jobs for competitors seeded in the DB with
a Facebook handle. Add `competitors` rows carrying
`{"platform": "facebook", "handle": "GinRummyPlus"}` (and the others) so the lane produces
rows. Also required before ANY scrape runs: the proxy purchase the config already flags
(scrape jobs refuse without a configured proxy, by design — identity isolation).

## 9. Own-post comment replies — go-live transport

The comment-ingestion path and the reply logic are built and scheduled (polls every ~12 min,
REQ-003-clean — our posts only), but the live comment SOURCE and reply TRANSPORT are
placeholders that fail loud-and-empty. Wiring one of them (Zernio's bundled inbox, or the
Meta Graph API comments edge for the page) is the go-live step — flagged ask-first in
`community/ports.py` because both are paid/audited surfaces. Until then the first-hour-reply
engagement lever from your guide is staged but not firing.
