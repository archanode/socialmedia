# GOVERNANCE-KEYS.md — Recommended values for the null keys in `config/invariants.yaml`

**Status:** DRAFT for operator review. No config file has been changed by this document.
**Author:** Claude (agent), 2026-09-08. **Decision authority:** operator only — every row below is
a recommendation, not an approval.

**Method.** For each null/empty key I read its full comment block in `config/invariants.yaml`
(cited by line number), the REQ it serves in `.planning/REQUIREMENTS.md`, the owning phase's
RESEARCH/VERIFICATION/REVIEW docs, and — where the value interacts with GRS's actual numbers —
`config/assets/ginrummysuper.yaml`. Where the file names a range, I used it. Where it names a
borrowed research guess, I said so and kept the guess labelled `[M]`/`[ASSUMED]`. Where the file
argues directly against a value existing yet, I recommend **STAY NULL** rather than invent one.

CLAUDE.md's rule governs this whole document: an `[M]` or `[ASSUMED]` number is a **posterior the
system tests**, never a fact, and the operator setting it is the human act that makes it legitimate
to write into a governance file at all.

---

## Summary table

| Key | Recommended | Evidence tier | Unblocks | Reversible |
|---|---|---|---|---|
| `exploration_floor` | **0.15** | `[V]` (REQ-012's own band, low end) | **First automated post** | Yes — one-line edit |
| `higgsfield_credit_reserve_floor` | **300** (portfolio-framed) | `[ASSUMED]` | **First generation-pipeline post** | Yes — one-line edit |
| `pairwise_correlation_ceiling` | **0.15** | `[M]` (measured system behaviour + convention) | Phase 5 REQ-021 audit (not yet wired to any caller) | Yes |
| `competitor_median_min_n` | **10** | `[M]` (04-RESEARCH borrowed guess) | Phase 4 outlier scoring | Yes |
| `playbook_rule_threshold` | **0.80** | `[E]`/`[V]` (REQ-006's own stated target) | Phase 6 playbook promotion (needs matured data first) | Yes |
| `pooling_shrinkage_k` | **STAY NULL** | — | — | n/a |
| `competitor_prior_weight` | **NEEDS OPERATOR JUDGEMENT — no AI-recommended number** | — | — | n/a |
| `account_tier_boundaries` | **STAY NULL** | — | — | n/a |
| `step_change_freeze_cycles` | **STAY NULL** | — | — | n/a |
| `step_change_sensitivity` | **STAY NULL** | — | — | n/a |
| `autonomy_graduation.*` (3 fields) | **STAY NULL** | — | — | n/a |
| `persona_tuning_requires_calibration` | **STAY NULL** | — | — | n/a |
| `persona_calibration_improvement_threshold` | **STAY NULL** | — | — | n/a |
| `evidence_thresholds` (empty dict, same class of gap) | **STAY EMPTY** | — | — | n/a |

**Two keys stand between the operator and a real automated post:** `exploration_floor` and
`higgsfield_credit_reserve_floor`. Every other key gates machinery that cannot fire yet regardless
of its value — Phase 6's learning loop needs ~20–30 matured observations (REQ-005) and production
holds **zero** rows in `posteriors`, `post_scores`, and `metrics_timeseries` (verified 2026-09-06/07
per 06-VERIFICATION/06-REVIEW). Setting those keys today changes nothing observable; setting the
first two does.

---

## Group A — unblock a first automated post

### `exploration_floor` (line 443)

**What it gates:** `strategy.allocator.allocate_exploration_slots`, called from
`orchestrator/stages/strategy_stage.py::run_calendar` as the first statement. Every monthly
calendar build for every channel refuses without it (`InvariantNotSet`, proven live in
05-VERIFICATION — every calendar built so far has done so with this call monkeypatched, never
through the real invariant).

**What happens today at null:** `run_calendar` cannot complete unattended. No calendar has ever
been produced by code that actually read this key.

**Recommended value: 0.15** (the low end of REQ-012's 15–25% band, `.planning/REQUIREMENTS.md`
lines 165–174; `strategy/allocator.py:197` `EXPLORATION_FLOOR_BAND = (0.15, 0.25)`).

**Reasoning.** `strategy/allocator.py` has a proven, measured defect (05-VERIFICATION, confirmed by
me against the source at `strategy/allocator.py:294-352`): `allocate_exploration_slots` uses
`math.ceil(slots * floor)`, so the resulting **share** can land above the band's own 25% ceiling —
enforced on the *input floor*, never on the *output share*. I recomputed the full legal input space
(`slots` 1–21, per `MAX_POSTS_PER_WEEK`) at each band value:

| floor | weekly volumes where share exceeds 25% |
|---|---|
| 0.15 | 1, 2, 3, 7 |
| 0.20 | 1, 2, 3, 6, 7, 11 |
| 0.22 | 1, 2, 3, 5, 6, 7, 10, 11, 14, 15, 19 |
| 0.25 | 1, 2, 3, 5, 6, 7, 9, 10, 11, 13, 14, 15, 17, 18, 19, 21 |

0.15 minimizes the number of weekly volumes that trip the (recorded-but-not-enforced)
`share_above_band` flag — 4 volumes out of 21, versus 6 at 0.20 and 16 at 0.25. It also minimizes
generation-slot cost: every exploration slot is a post whose attribute combination the model is not
confident about, generated at real Higgsfield credit cost against a hard €500/mo cap
(`ginrummysuper.yaml:634`) and a small owned audience (1,885 IG / 35,000 FB followers) — the
conservative direction here is *fewer* forced-exploration slots, not more, because REQ-021's
decorrelation design (not this floor) is what actually protects against template convergence.

**One thing no floor value fixes, and the operator should know it going in:** at exactly **7 posts
per week** (daily posting — the cadence `generation_budget` in `ginrummysuper.yaml:285` casually
assumes), `ceil(7×floor)` is always ≥2 for any floor in the legal band, so the share is always
≥28.6% regardless of which legal floor is chosen. This is a property of 7 not being cleanly
divisible into a 15–25% band, not a bad choice of floor. `strategy/allocator.py` deliberately does
**not** enforce the output band (enforcing it would force *fewer* than the floor's minimum on some
weeks, which is the exact starvation REQ-012 forbids) — it only records `share_above_band=True` as
a fact on the row. **Recommendation to the operator:** either avoid landing any channel on exactly
7 posts/week, or accept that a 7/week channel will always show `share_above_band=True` and treat it
as informational, per the code's own documented design, not as a violation to chase.

**Falsifies the choice:** if the operator's actual planned cadence per channel turns out to
concentrate on volumes where 0.20 or 0.25 perform equally well and a stronger exploration push is
wanted for compliance reasons (template-convergence risk), 0.20 is defensible — it is still inside
the band and only adds two bad volumes (6, 11) to the four 0.15 already has.

**Reversibility:** trivial — one YAML edit, takes effect on the next calendar build.

---

### `higgsfield_credit_reserve_floor` (line 86)

**What it gates:** the REQ-009 shared-pool guard. The Higgsfield credit pool is shared with the
operator's own manual Studio use (confirmed 2026-09-03: balance fell 1132.5 → 912.99 in about a
day, of which Phase 3's automated plans accounted for only 0.60 credits — the other ~219 were hand
use). `cost_ledger` only sees this system's own calls, so a guard checking only the ledger will
approve a generation stage while the real vendor balance is already drained, and the run then dies
mid-cycle on a hard vendor error instead of refusing gracefully. This floor is the number below
which no generation stage may launch, checked against the **live** vendor balance.

**What happens today at null:** every generation stage launch is refused (fail-closed, same
mechanism as `spend_cap_usd`).

**Recommended value: 300 credits, PORTFOLIO-framed** (i.e., one number for the whole Higgsfield
subscription, not per-asset).

**Reasoning — framing.** The file explicitly declines to choose between a per-asset reserve (matches
the €500/mo per-asset cap framing) and a portfolio reserve (matches how Higgsfield actually meters —
the pool is not divided by asset). I recommend **portfolio** for one concrete, time-bound reason:
`ginrummysuper` is the only real asset (`config/assets/` has exactly one asset record), so the two
framings are numerically identical today — there is no cost to picking one now. Portfolio is the
simpler mechanism to implement against a single vendor-reported number
(`workspace list --json`'s `credits` field, already parsed by 03-01's tracer per the file's own
citation) and requires no per-asset attribution logic that would need to be built and then possibly
rebuilt once a second asset exists. **This is a placeholder framing, not a permanent one** — the
day a second asset is added, this decision needs to be revisited, because per-asset budgets stop
being numerically equivalent to a single portfolio number.

**Reasoning — magnitude.** The only measured data point is a single day of manual use: ~219
credits. I recommend reserving roughly 1.5× that single observation — 300 credits — as a floor
below which no automated generation may launch. This leaves the operator comfortable manual-use
headroom for at least one typical day, with margin, while still being small relative to the Ultra
plan's monthly base (3,000/6,000/9,000 credits — `ginrummysuper.yaml:279`) so it does not
meaningfully cut into the system's own generation budget (~300 credits/month at the daily cadence
the asset file estimates, `ginrummysuper.yaml:285`).

**Evidence tier: `[ASSUMED]`, honestly.** One day of manual-use observation is not a distribution —
it is a single sample. This number should be revisited once a few weeks of the operator's actual
hand-use pattern are on record; if manual draws are lumpier than one day suggests (e.g., a single
large hand-generation session), 300 could prove too thin and the guard would let a stage launch into
an empty pool exactly as REQ-009 exists to prevent.

**Falsifies the choice:** any observed manual draw noticeably larger than ~300 credits in a day (the
operator doing a bigger Studio session) should raise this number immediately — the floor exists
precisely to not be caught by that.

**Reversibility:** trivial — one YAML edit.

---

## Group B — recommended values for learning-loop keys (none of these unblock anything today; all gate machinery with zero production data to run against)

### `pairwise_correlation_ceiling` (line 487)

**What it gates:** `strategy.correlation.audit_calendar_correlation` (REQ-021 criterion 5). **Not
wired to any production caller yet** (per REQUIREMENTS.md's REQ-021 status note — "the audit has
ZERO production callers"), so setting this changes nothing observable today; it only unblocks the
audit whenever it does get wired.

**Recommended value: 0.15** (Cramér's V).

**Reasoning.** 05-RESEARCH's proposed 0.3 is explicitly flagged `[ASSUMED]` — "a general-statistics
'moderate association' convention, sourced from no requirement, no brief section and no measurement
this project has taken" (`invariants.yaml:472-476`). I am not endorsing that number as-is. What the
file *does* offer that is not folklore is a **measurement**: `strategy/allocator.py`'s own
pairwise-balanced greedy design measures 0.03–0.07 on its worst pair over an aligned quarter
(measured 2026-09-05/06, cited at `invariants.yaml:483-486` and confirmed in
`strategy/allocator.py:107-144`). A ceiling of 0.15 is roughly 2–5× that measured worst case —
comfortable headroom for today's design to pass cleanly — while sitting at half the textbook 0.3
default, which is the conservative direction the task's own guidance prefers (tighter catches
confounds sooner; the cost of being wrong tight is a visible, correctable refusal, while the cost of
being wrong loose is an undetected confound feeding false-confident attribute-effect claims into
REQ-011 hypotheses). Note the file's own warning: a **straddled** (not calendar-aligned) 13-week
audit window measures materially worse at low weekly volumes (0.244 at 4 posts/week vs 0.03-0.07
aligned) — whatever ceiling is set, the audit should be run with `design_cycle_window`-aligned
windows, or a low-volume channel's honest calendar will look like a false positive.

**Evidence tier: `[M]`** — reasoned from real measurement of this system's own design, not sourced
from a requirement or a primary study.

**Falsifies the choice:** if the operator plans very low weekly volumes per channel (4 posts/week
sits closest to the measured 0.244 straddled worst-case), 0.15 could produce false-positive
offender reports on straddled windows even though the aligned-window design is fine — the fix there
is aligning the audit window, not loosening the ceiling.

**Reversibility:** trivial, and currently inert (no caller) — low-risk to set now.

---

### `competitor_median_min_n` (line 125)

**What it gates:** `research`-stage outlier scoring — the minimum in-window post count a competitor
needs before their median view count is trusted as a denominator.

**Recommended value: 10.**

**Reasoning.** This is 04-RESEARCH's own suggestion, and the file is explicit that it is
**borrowed, not sourced** — "the brief only ever set a 5–10-example floor for trusting a PATTERN,
never for a median denominator, so the suggestion is borrowed rather than sourced"
(`invariants.yaml:116-121`). I am recommending it anyway, distinctly from `pooling_shrinkage_k`
below, because it is at least anchored to an existing, related trust floor already in force
elsewhere in the codebase (`research.tagging.PATTERN_MIN_EXAMPLES = 5`), rather than invented from
nothing — the analogy is closer than a generic statistics convention. 10 also sits at the midpoint
between "high enough to exclude a 2-post viral fluke" and "low enough to not starve the exact new,
small competitor accounts the outlier metric exists to surface" — the trade-off the file names
directly.

**Evidence tier: `[M]`** — explicitly a borrowed guess, not a measurement or a requirement.

**Falsifies the choice:** if early research-stage runs show `n=10` still producing visibly noisy
medians for small competitors (a handful of posts with one outlier dominating), the floor should
rise; if it is starving out every new competitor account, it should fall. Neither can be checked
without `research_trigger_enabled` turning on, which is itself null-by-default (currently `false`).

**Reversibility:** trivial.

---

### `playbook_rule_threshold` (line 360)

**What it gates:** `PlaybookEntry.is_a_rule_in_force` (REQ-006) — the posterior probability at or
above which a validated playbook entry counts as a rule in force rather than a hypothesis under
test.

**Recommended value: 0.80.**

**Reasoning.** Unlike the other keys in this group, this one is **not** a borrowed guess — REQ-006's
own approved text says "below ~80% posterior it is a hypothesis under test, not a rule in force"
(`.planning/REQUIREMENTS.md`, REQ-006). The file's objection is narrowly to writing `0.80` **as a
hardcoded constant in code**, because that would silently convert an approximation into an exact
boundary no one decided precisely (`invariants.yaml:347-350`). Writing it here, in the governed
YAML slot built for exactly this purpose, is the opposite of that failure — it is the designed
mechanism for turning REQ-006's stated intent into an enforceable number, with the number visible,
attributable to an operator decision, and one edit away from changing.

**Evidence tier: `[E]`/`[V]`** — sourced directly from the accepted requirement text, not from
external research or folklore.

**Note on conservatism:** REQ-005's separate `n_obs` check is the actual evidence-sufficiency gate;
this threshold answers "is the belief strong" only, never "is there enough evidence to act"
(`invariants.yaml:357-359`). Because this key currently has zero production impact (0 rows in
`playbook`, `posteriors`, `post_scores`), there is no cost to taking the requirement's own number
literally rather than padding it. If the operator wants extra conservatism against a false
"rule-in-force" promotion before real data accumulates, 0.85 is a defensible tightening — but 0.80
is what REQ-006 actually asks for.

**Reversibility:** trivial, and currently inert.

---

## Group C — STAY NULL (recommending a value here would be exactly the [M]-into-fact laundering CLAUDE.md forbids)

These keys are not oversights. Each either has **zero** basis anywhere in the brief, requirements,
or measurement (not even a borrowed guess) — or exists in a pair where setting one without its
sibling produces a governance number that looks decided but is not.

### `step_change_sensitivity` (line 287) and `step_change_freeze_cycles` (line 254) — together

The file is explicit and I am not second-guessing it: "the freeze WINDOW above is ungoverned by
anything in this project, and the DETECTION THRESHOLD is the same class of number. Hardcoding one
while null-ing the other would say the project had decided the harder half"
(`invariants.yaml:278-281`). Both keys were confirmed by 06-RESEARCH's direct search to appear
**nowhere** — not in the brief, not in REQUIREMENTS.md, not in the roadmap — unlike, say,
`pairwise_correlation_ceiling`, which at least has a proposed-and-flagged research number. There is
no borrowed guess to even label `[ASSUMED]` here; a number would be pure invention.

**What staying null costs today:** nothing observable. `step_change` detection has a scheduled
caller (06-05) but the cross-asset clause needs two real independent assets on the same platform,
and production has exactly one (`ginrummysuper`). No real platform shift has ever been observed by
this system. Both governance numbers remaining null means nothing is judged and nothing is frozen —
which is also honestly the correct state, since there is nothing to freeze yet.

**When to revisit:** once a second real asset exists on a shared platform, or once the operator has
opinions about how many bad months constitute "not a bad month" for THIS business (a genuinely
operator-scoped judgement about risk tolerance, not something derivable from the codebase).

---

### `persona_tuning_requires_calibration` (line 390) and `persona_calibration_improvement_threshold` (line 423) — together

**Recommended: STAY NULL**, and the file's own reasoning is unusually direct: "NULL IS ALSO THE
FACTUALLY CORRECT STATE. Production holds zero matured `post_scores` rows, so there is nothing any
persona could be calibrated against" (`invariants.yaml:383-385`). Setting `persona_tuning_requires_
calibration: true` without also setting the improvement threshold "buys nothing," and the file
states it will not infer one from the other. There is no legitimate basis for either number today —
this is the textbook case the task's own instructions call out by name, and I am not producing one.

**When to revisit:** once real published-post KPIs exist to calibrate personas against at all.
Setting these before that point risks exactly the Goodhart failure D-53.3 exists to prevent — tuning
personas against a measuring instrument inside the loop.

---

### `pooling_shrinkage_k` (line 234)

**Recommended: STAY NULL.**

Distinguishing this from `competitor_median_min_n` above: that key at least has 04-RESEARCH's
borrowed 5–10 figure to anchor to. This one has **no borrowed figure at all** — the file states
plainly "Nothing in the brief, REQUIREMENTS.md or the roadmap names a pooling strength, and this
project has zero accumulated observations to fit one from (verified 2026-09-06: posteriors 0 rows,
post_scores 0 rows). A number written here today would be a guess wearing a governance file's
authority" (`invariants.yaml:225-229`). That sentence is the file warning against exactly what this
document exists to avoid doing. I am not recommending a "weakly informative default" (e.g. k=1)
either, because that would be presenting a textbook Bayesian convention as if it were grounded in
this project's data, which it is not.

**When to revisit:** once `posteriors` has real rows and a channel column to be scoped by (the
REQ-022 status note flags `posteriors` currently has no channel column at all — a second gap ahead
of this one).

---

### `account_tier_boundaries` (line 340)

**Recommended: STAY NULL — this one is closer to a `[F]` folklore exclusion than an `[M]` judgement
call.**

The file's own words: "Every 'nano/micro/macro' follower table this project has seen is
marketing-agency prose with no primary source behind it — exactly the `[F]`/`[M]` material CLAUDE.md
excludes — and the numbers differ by an order of magnitude between sources"
(`invariants.yaml:334-337`). CLAUDE.md is unambiguous that `[F]` folklore is "excluded entirely. Not
a weak rule, not a low-weight prior, not a comment that hedges. Gone." I looked for a way to derive
tiers from GRS's own data instead of industry tables and could not find one: the asset has exactly
two data points (35,000 FB, 1,885 IG) and no competitor follower counts are tracked anywhere in this
codebase, so there is no non-folklore source to build boundaries from even for a single asset, let
alone a general nano-through-mega scale meant to classify accounts this system has never measured.

**When to revisit:** if this project ever collects primary-sourced follower-count data across a
real cohort of accounts (its own channels plus scored competitors), boundaries could be derived
from that distribution's own quantiles rather than from someone else's marketing deck — that would
be a measurement, not folklore.

---

### `autonomy_graduation.min_cycles` / `.pass_rate_threshold` / `.approval_rate_threshold` (lines 553-555)

**Recommended: STAY NULL, all three together** (they gate the same decision and the file requires
them to be set together — "all three are null on purpose").

The file gives illustrative numbers purely to frame the trade-off ("say 30 cycles at 0.95/0.95" vs
"say 5 at 0.6/0.6") and then explicitly disclaims them: "Writing a plausible 0.9/0.9/10 here would
be inventing a governance constant from nothing and letting later work cite it as settled — the
`[M]-into-fact` failure CLAUDE.md names as this project's most likely cause of death, arriving
through a YAML key" (`invariants.yaml:536-539`). This is the file naming CLAUDE.md's central risk
by name for this specific key. D-54 says learning starts cold; production has published **one** real
post (2026-08-31); there is no cohort to calibrate a pass rate against, and no cycle history exists
to test any of the three numbers against. I am not producing illustrative-example numbers dressed up
as a recommendation.

**Asymmetry worth flagging to the operator directly** (not a recommendation, a framing): a channel
promoted to unattended too early publishes to a live brand page without asking, and the only thing
that pulls it back afterward is a safety-gate failure or a rejection that has *already reached an
audience*. That asymmetry argues for erring toward the tighter illustrative example (more cycles,
higher thresholds) whenever the operator does set these — but the actual numbers depend on how much
manual-approval friction the operator is willing to tolerate per channel, which is a business
preference this document cannot derive.

**When to revisit:** once each channel has enough real approval cycles on record for `min_cycles`
to mean something — currently `ops.graduation.channel_cycle_history` has almost nothing to count.

---

### `competitor_prior_weight` (line 312) — special case: not a "stay null," a "not mine to pick"

**Recommended: no AI-suggested number. This is the one key in the file where the operator should
set a value personally, without an anchor from me, and the file says so directly.**

The comment is the most pointed in the entire file: "this is the key with the sharpest failure mode
in this file. CLAUDE.md names laundering an `[M]` into a fact as this project's most likely cause of
death, and a competitor prior is that laundering's shortest path: other people's posts, in other
people's niches, under other people's audiences, becoming a confident number about ours. The weight
is the size of that leap **and it is not Claude's to pick**" (`invariants.yaml:301-306`, emphasis in
the source). I am treating that sentence as binding on this document specifically, not just on
runtime code. I will frame the trade-off instead of a number: a **low** weight (e.g. 1–2
pseudo-observations) makes a cleared competitor pattern barely move a channel's prior off the
uninformative Beta(1,1) baseline — safe, but close to not using the competitor signal at all, which
somewhat wastes the reason this system tracks ~15 competitors per asset. A **high** weight (e.g.
10+) lets other publishers' audiences, in a niche GRS does not fully share (45+ US women vs. the
mixed competitor set in `ginrummysuper.yaml`'s competitor block), meaningfully shape what GRS's own
posteriors start out believing before GRS has posted anything. This is a bet about how much the
operator trusts the competitor cohort to resemble GRS's own audience, which is exactly the kind of
call the file says belongs to a human.

**Related, and NOT this number:** `research.tagging.PATTERN_MIN_EXAMPLES = 5` / `PATTERN_MIN_
CREATORS = 2` already gate whether a competitor pattern is *real* at all — this key only governs how
much a real one is allowed to say about GRS specifically.

---

### `evidence_thresholds` (line 209, empty dict — not `null` but the same governance class)

**Recommended: STAY EMPTY**, flagged here because it fails the same way as the null scalars even
though its "unset" state is `{}` rather than `None`.

06-RESEARCH proposes `credible_level: 0.9, target_halfwidth: 0.1` for the closed KPI vocabulary and
labels it `[ASSUMED]` in the same breath — "a plausible pair of numbers sourced from no requirement,
no brief section and no measurement this project has taken" (`invariants.yaml:206-209`). Same
reasoning as `pooling_shrinkage_k`: no requirement anchors these two numbers, and there is nothing
in `metrics_timeseries`/`post_scores` yet to check a proposed precision target against. An empty
dict is documented as a legitimate, unchanged, correct contract (`get_evidence_thresholds()`
returning `{}` today is not a bug) — what fails closed is asking for a specific KPI's precision
(`get_evidence_precision`), which is the intended behavior until an operator sets real targets.

**When to revisit:** once real `post_scores`/`metrics_timeseries` data exists for at least one KPI
in `agents.hypotheses.KPI_VOCABULARY`, a target halfwidth could be chosen with reference to that
KPI's actual observed variance — closer to what REQ-005 asks for than a guessed pair would ever be.

---

## What this document deliberately does not cover

`brand_voice: {}` and `legal: {}` (lines 559, 564) are empty but are **not** governed by the same
fail-closed mechanism — `config/settings.py::get_brand_voice` and `get_legal` both default silently
to `{}` rather than raising (`config/settings.py:932-939`). They are optional portfolio-level
overlays, not circuit breakers with a documented "null is FAIL-CLOSED" contract, so they are outside
this document's scope of "null governance keys that gate something." If the operator wants
portfolio-wide voice/legal rules beyond what `config/assets/ginrummysuper.yaml`'s own `voice:` and
compliance blocks already carry, that is a separate, non-blocking decision.
