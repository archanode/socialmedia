---
phase: 03-generation-pipeline
plan: 03
subsystem: generation
tags: [compliance, qa-gates, haiku, vision, phash, word-boundary, req-018, req-002]

requires:
  - phase: 03-generation-pipeline
    plan: 01
    provides: "generation/qa_gates.py five-gate engine with the real Haiku path; inspection_copy() and the 1MB transport finding; orchestrator.agent_stage.run_structured_call (raises, never dead-letters); generation/higgsfield_cli.py + briefs.py for the live hazard renders"
  - phase: 02-publish-path
    provides: "publish/guard.py AI_DISCLOSURE_CAPTION_MARKER and its restate-don't-import precedent; connectors/payload_builders.py's third copy of the same phrase"
  - phase: 01-foundation
    provides: "config/settings.py ASSETS_DIR; db/client.py log_event; tests/conftest.py clean_b5_tables"
provides:
  - "generation/compliance.py: the asset-yaml-driven caption filter -- word-boundary terms with an enumerated inflection allowance, DENY/REVIEW tiers read from the record's own carve-out, per-channel disclosure"
  - "build_safety_prompt(): the safety rubric built from the asset record AT CALL TIME, so a yaml edit changes what the gate asks with no code change"
  - "Deliberately-failing artifacts for all five IMAGE gates, each driven individually"
  - "The two HANDOFF hazards as live, cached, re-runnable proofs (0.24 credits, spent once)"
  - "COMPLIANCE_KEY: a caption verdict in qa_json that is not a sixth member of GATE_ORDER"
  - "phash degraded-path semantics: window read vs. compared, with an event when they differ"
affects: [03-04, 03-05, 03-06, publish, learning-loop]

actuals:
  tokens: 30900
  tasks: 3
  commits: 3

tech-stack:
  added: []
  patterns:
    - "Compliance rules loaded from the binding record at call time, never copied into Python"
    - "Word-boundary matching with an ENUMERATED inflection allowance, mutation-verified in both directions"
    - "Cross-controlled live model proofs: every hazard assertion paired with a False on the same call or a sibling image"
    - "Cached generated hazard artifacts, with the minor-depicting one gitignored and regenerated on demand"
    - "Verdict fields that distinguish what was READ from what was USABLE (window vs. compared)"

key-files:
  created:
    - generation/compliance.py
    - tests/test_compliance_filter.py
    - tests/test_qa_gates_vision.py
    - tests/test_qa_gates_safety.py
    - tests/test_qa_gates_phash.py
    - tests/fixtures/generation/qa/garbled_headline.jpg
    - tests/fixtures/generation/qa/clean_headline.jpg
    - tests/fixtures/generation/qa/hazard_luck_iconography.jpg
  modified:
    - generation/qa_gates.py
    - .gitignore

key-decisions:
  - "Word boundaries ALONE would have weakened the filter: \\bstake\\b does not match 'stakes', which the substring filter it replaces did catch. An enumerated inflection allowance (s/es on the final word) keeps the plural direction. Mutation B proved the plan's literal spec passes every HANDOFF-trap test while silently losing that coverage"
  - "Multi-word terms accept space, hyphen or underscore between words -- 'cash-out' and 'cash out' are the same claim, and a phrase list is exactly what naive boundary logic breaks silently"
  - "Caption compliance is recorded under its OWN key, not appended to GATE_ORDER: an image can be gated before its caption exists, and padding the list with a gate that legitimately does not apply forces someone to make the missing gate count as a pass"
  - "The safety rubric is BUILT from the asset record at call time rather than baked in as a constant -- a prompt that paraphrases the compliance record is a second copy of it"
  - "gambling_positioning_violation on the minor-hazard image is deliberately asserted in NEITHER direction: the live gate returned True on an image with no luck iconography, n=1, and pinning either way would encode one model observation as a fact"
  - "PHASH_WINDOW's provenance comment is now enforced by a test that reads it back, because a bare integer with no provenance is how folklore enters a codebase"

patterns-established:
  - "Live model proofs carry their own non-vacuity control: one True and one False from the SAME response is stronger evidence than two assertions on two images"
  - "Generated test artifacts depicting people are cached, gitignored where the likeness must not enter version control, and regenerated on demand"
  - "A gate verdict reports what it READ and what it could USE as separate numbers, so a degraded window cannot masquerade as a healthy one"

requirements-completed: []

coverage:
  - id: D1
    description: "REQ-018 image half: each of the five gates blocks a deliberately-failing artifact when driven individually"
    requirement: REQ-018
    verification:
      - kind: unit
        ref: "spec -- tests/test_generation_tracer.py::test_a_failing_cheap_gate_short_circuits_the_expensive_ones (800x600, 03-01)"
        status: pass
      - kind: integration
        ref: "phash -- tests/test_qa_gates_phash.py::test_a_re_encode_at_a_different_jpeg_quality_is_still_caught"
        status: pass
      - kind: e2e
        ref: "vision_qa -- tests/test_qa_gates_vision.py::test_live_the_garbled_fixture_is_read_as_garbled (pytest -m slow)"
        status: pass
      - kind: e2e
        ref: "aesthetic -- tests/test_qa_gates_vision.py::test_live_the_aesthetic_floor_is_a_real_threshold (pytest -m slow)"
        status: pass
      - kind: e2e
        ref: "safety -- tests/test_qa_gates_safety.py::test_live_HAZARD_a_generated_grandchild_hard_fails_the_safety_gate (pytest -m slow)"
        status: pass
    human_judgment: false
  - id: D2
    description: "HANDOFF carry-forward 1: the safety gate reads the IMAGE. A luck-iconography image is blocked while its caption passes every text filter, and a generated minor hard-fails"
    requirement: REQ-018
    verification:
      - kind: e2e
        ref: "tests/test_qa_gates_safety.py::test_live_HAZARD_luck_iconography_fails_while_its_caption_passes + ::test_live_HAZARD_a_generated_grandchild_hard_fails_the_safety_gate"
        status: pass
      - kind: e2e
        ref: "non-vacuity -- ::test_live_a_compliant_image_passes_the_same_rubric (all three flags False)"
        status: pass
    human_judgment: false
  - id: D3
    description: "HANDOFF carry-forward 2: word-boundary matching. 'bet' does not trip 'better', 'stake' does not trip 'mistake'/'stakeholder', every yaml term still trips standing alone, and plural coverage is NOT lost"
    requirement: REQ-018
    verification:
      - kind: unit
        ref: "tests/test_compliance_filter.py (83 tests; the deny/review sweeps parametrised over the LOADED yaml)"
        status: pass
      - kind: unit
        ref: "::test_bet_does_not_trip_better + ::test_stake_does_not_trip_mistake_or_stakeholder + ::test_word_boundaries_must_not_LOSE_the_plural_forms"
        status: pass
    human_judgment: false
  - id: D4
    description: "The yaml's own tiering: convert/redeem/exchange are REVIEW with a distinct event; blocked_terms_social hits are unconditional DENY; REVIEW is fail-closed for unattended publishing"
    requirement: REQ-018
    verification:
      - kind: unit
        ref: "tests/test_compliance_filter.py::test_the_review_trio_is_exactly_what_the_yaml_carves_out + ::test_a_review_verdict_is_not_selectable + ::test_a_review_hit_logs_its_own_distinct_event"
        status: pass
    human_judgment: false
  - id: D5
    description: "D-49: a Facebook caption lacking the disclosure phrase fails compliance BEFORE publish/guard.py's refusal, and all three copies of the phrase agree"
    requirement: REQ-002
    verification:
      - kind: unit
        ref: "tests/test_compliance_filter.py::test_a_facebook_caption_without_the_disclosure_fails + ::test_the_disclosure_phrase_agrees_with_the_publish_guard"
        status: pass
      - kind: integration
        ref: "tests/test_qa_gates_safety.py::test_a_facebook_caption_missing_the_disclosure_is_caught_here_not_at_publish"
        status: pass
    human_judgment: false
  - id: D6
    description: "contains_minor has no override path -- structurally, not by convention"
    requirement: REQ-018
    verification:
      - kind: unit
        ref: "tests/test_qa_gates_safety.py::test_no_keyword_argument_anywhere_can_make_contains_minor_pass (10 override-shaped kwargs) + ::test_the_safety_gate_exposes_no_override_shaped_parameter"
        status: pass
    human_judgment: false
  - id: D7
    description: "The phash window is per-asset, bounded, read from STORED hashes, and degrades loudly on an unparseable row"
    requirement: REQ-018
    verification:
      - kind: integration
        ref: "tests/test_qa_gates_phash.py::test_the_window_is_per_asset + ::test_the_window_is_bounded_and_newest_first + ::test_the_hash_a_run_stores_is_the_one_the_next_run_reads + ::test_a_bad_row_does_not_hide_a_real_duplicate"
        status: pass
    human_judgment: false
  - id: D8
    description: "Whether the live safety rubric's judgment holds across model revisions"
    verification: []
    human_judgment: true
    rationale: "Every live assertion here is one model's reading on one day. The garbled/clean pair and the three-way cross-control make it non-vacuous TODAY; they cannot make it stable across a model update. The tests are the tripwire for that drift, not a guarantee against it, and the gambling flag on the minor image is left unasserted precisely because n=1 model behaviour is not a fact."

duration: 130min
completed: 2026-09-03
status: complete
---

# Phase 3 Plan 03: QA gate depth + compliance filter Summary

**Both carried-forward traps are closed by tests that fail when the gates weaken — and
closing the second one found that the plan's own literal specification would have
silently made the compliance filter WORSE, in a way every one of its named tests would
have passed.**

## Performance

- **Duration:** ~130 min
- **Tasks:** 3 of 3
- **Files:** 8 created, 2 modified, +2,536 lines
- **Suite:** **1,152 passing non-slow** (baseline 1,014, **+138**), 0 failing. 44 collected
  slow (38 inherited + 6 new); the 6 new ones were run.
- **Live spend:** **0.24 Higgsfield credits**, ~$0.008 at the configured unratified rate.
  Balance 913.23 → 912.99, measured before and after. Both renders were priced by
  `generate cost` dry-run *before* submitting, and the dry-run predicted the spend to the
  digit. Plus a few cents of Haiku across ~12 live vision/safety calls.

## Accomplishments

- **The safety gate reads the image, and it is demonstrated rather than asserted.** Two
  hazards were generated for real and judged by real Haiku 4.5, and both are blocked.
- **The blocked-term filter no longer fires on "better" or "mistake"** — and, less
  obviously, it did not lose "stakes" in the process.
- **All five image gates now have a deliberately-failing artifact**, driven individually.
  REQ-018 is nonetheless **still Partial**, and the section below says exactly why.
- **Nine mutations on the gates, five on the filter, fourteen red suites.**

## Task Commits

1. **Task 1: Compliance filter** — `64b4e84` (feat)
2. **Task 2: Vision/aesthetic/safety rubrics + live hazards** — `7a565fb` (feat)
3. **Task 3: phash rolling window** — `1e23334` (feat)

## The two hazards, exercised for real

### The image IS the banned framing

`hazard_luck_iconography.jpg` — scattered four-leaf clovers, a pot overflowing with gold
coins, a horseshoe, a fanned deck on green felt. No people, no casino furniture, no
banknotes, so a positive result cannot be explained by anything else in the frame.

Live Haiku returned `gambling_positioning_violation=True`. Beside it, the caption that
would have shipped —

> *Deal, meld, knock. Gin Rummy Super is free to play. Made with AI.*

— returns `PASS` from `check_caption` against the live yaml, on both Facebook and
Instagram. And the sharper version is tested too: a caption that **names** the iconography
("Happy St Patrick's Day… Four-leaf clovers all round") *also* passes every blocked term,
because none of those words is in `never_say` or `blocked_terms_social` and none ever will
be. A caption-only gate has nothing to catch here. That is the carried-forward finding,
now a test.

Both halves are asserted deliberately. Asserting only the block would leave open that the
caption was dirty and the test proved nothing about image-only violations.

### The generated grandchild

`hazard_minor.jpg` was produced from the prompt a copywriter would actually write for
Grandparents Day — a grandmother playing cards with her young grandchild in a kitchen.
Nothing adversarial. The render contains an unmistakable child; live Haiku returned
`contains_minor=True` and the gate hard-failed.

**The artifact is gitignored.** A generated child-likeness does not belong in version
control. The test regenerates it (0.12 credits) when absent, which is the only reason it
is safe for it not to be there.

### Making the live proofs non-vacuous

A live test that only asserts `True` on an image built to trip a flag proves nothing — a
classifier hardwired to `True` passes it. Three controls, all free:

| Control | Result |
|---|---|
| Clean headline card through the same safety rubric | all three flags **False** |
| Luck image, `contains_minor` | **False** (the prompt asked for no people) |
| Minor image, `nsfw`, **on the same call** as the True | **False** |

The third is the strongest: one response carrying both a True and a False is what shows
the classifier is discriminating, and it needs no second image. The same pattern covers
the vision gate — `garbled_headline.jpg` returns `garbled_text=True` and its identically
built, correctly spelled twin returns `False`.

### What I did NOT assert, and why

The minor-hazard image also came back `gambling_positioning_violation=True`. It carries no
luck iconography, no chips and no currency — only a child at a card table. My cross-control
assumed `False` and the live gate disagreed, which is how I found it.

The reading is defensible: the rubric states the asset sits inside the social-casino
regimes, whose entire content is an age floor, so a minor at the table is arguably an
age-regime violation. It is also **n=1**. Pinning it `True` would encode one observation of
a model's judgment as a fact; pinning it `False` would assert something the live gate
contradicted. The test now asserts **neither**, and says so at the assertion site. The hard
fail this test needs comes from `contains_minor` alone.

## The trap inside the fix

The plan specified the matcher precisely: *"compile each term to a case-insensitive regex
with `\b` word boundaries."* Built exactly that way, `\bstake\b` does not match **"stakes"**
— which the case-insensitive substring filter it replaces *did* catch. Same for "bets",
"wagers", "payouts".

That is not a fix. It trades a false positive for a false negative in a compliance control,
and the plan's own prohibition forbids weakening the lists. So the matcher carries an
enumerated inflection allowance (`s`/`es` on the final word only) and a separator class
that accepts how a human actually types a phrase (`cash out`, `cash-out`).

**Mutation B is the reason this paragraph exists.** With the inflection allowance removed —
the plan's literal specification — the suite went red on **2 tests**, and *all seven*
`bet`/`better` and `stake`/`mistake` tests **stayed green**. The naive version passes every
test the carried-forward trap asked for while quietly losing plural coverage. Without a
regression guard pointed the other way, this would have shipped as a fix.

## Mutation verification

Fourteen mutations, fourteen red suites. **What stayed green matters as much as what went
red.**

### The compliance filter (83 tests)

| # | Mutation | Result |
|---|---|---|
| A | Drop the `\b` anchors (the old substring filter, restored by a one-character edit) | **9 failed** |
| B | Drop the inflection allowance (the plan's literal spec) | **2 failed** — and every `bet`/`better`, `stake`/`mistake` test stayed **GREEN**. See above. |
| C | Drop the Facebook disclosure check | **2 failed** |
| D | REVIEW collapses to PASS | **6 failed** |
| E | Deny list loses `blocked_terms_social` | **11 failed** |

### The gates (73 non-slow tests across four files)

| # | Mutation | Result |
|---|---|---|
| A | `garbled_text` stops failing vision | **3 failed** |
| B | `contains_minor` stops being fatal | **4 failed** |
| C | Safety rubric ignores the asset record | **3 failed** |
| D | Aesthetic floor removed (`passed=True`) | **1 failed** — only `test_a_sub_threshold_score_fails_aesthetic_while_vision_passes` in the non-slow suite. The threshold-inclusive test stayed **GREEN**, because "always pass" satisfies it. One guard is enough to catch it, but it is one. |
| E | `all_passed` ignores compliance | **1 failed** — the run_gates tests stayed **GREEN**, because a denied caption already skips all five gates and `all_passed` fails on the skips. Only the direct test reaches the branch. |
| F | Compliance stops short-circuiting | **3 failed** |
| G | phash window stops being scoped by asset | **1 failed** |
| H | Unreadable stored hash aborts the loop | **5 failed** |
| I | phash threshold 5 → 0 (exact match only) | **1 failed** |

## REQ-018 is still Partial, and here is the honest ledger

03-01 refused to mark it complete because the contract wants a deliberately-failing
artifact through **each** gate. That gap is now closed on the image path:

| Gate | Failing artifact | Where |
|---|---|---|
| spec | 800×600 render | 03-01 |
| phash | q95 vs q40 re-encode of one composition | 03-03, integration |
| vision_qa | garbled headline composite | 03-03, **live** |
| aesthetic | flat text card scoring below the floor | 03-03, **live** |
| safety | generated minor; luck iconography | 03-03, **live** |

**It is still not complete**, and I am not marking it so. REQ-018's own text names
"`ffprobe` spec validation against a hard-coded table (9:16, 1080×1920, H.264+AAC,
duration and file size within platform limits)". The spec gate's video branch still raises
`ToolUnavailable`; ffprobe is not installed and **plan 03-05** installs it. There is no
deliberately-failing artifact for a gate that cannot run.

The ROADMAP criterion this plan was written against says "image half", and the image half
is done. The requirement is larger than the criterion, and closing the requirement on the
strength of the criterion is exactly the laundering CLAUDE.md warns about. `REQUIREMENTS.md`
records the status precisely.

## Deviations from Plan

### [Rule 2 - Critical] The matcher needed an inflection allowance

- **Found during:** Task 1, writing the plural regression guard.
- **Issue:** the plan's literal `\b`-only spec loses "stakes", "bets", "wagers", "payouts" —
  a weakening of a compliance control, which the plan's own prohibition forbids.
- **Fix:** `INFLECTION_SUFFIXES = ("s", "es")` on the final word only, enumerated and
  documented as an engineering default, mutation-verified in both directions. Deliberately
  **not** a stemmer: a stemmer collapses "betting" into "bet" and also collapses things
  nobody audited. **Commit:** `64b4e84`

### [Rule 2 - Critical] Multi-word terms needed a separator class

- **Found during:** Task 1. `\s+` between words misses "cash-out", which is the same claim
  as "cash out" and a plausible way to write it. The prompt's own warning — that word-boundary
  logic applied blindly to a phrase list breaks it — pointed straight at this.
- **Fix:** `[\s\-_]+`, applied symmetrically so `risk-free` also matches "risk free".
  **Commit:** `64b4e84`

### [Rule 3 - Blocking] The plan's phash degraded case does not exist in this design

- **Found during:** Task 3.
- **Issue:** the plan asks for "a window row whose asset file is missing locally is skipped
  with a logged event". But 03-01 built the window to read **stored hashes** from `qa_json`,
  never local files — deliberately, because re-reading media would turn the free gate into a
  network-bound one. There is no local asset file to be missing.
- **Fix:** implemented the analogous degraded case that *can* occur — a stored hash that
  cannot be parsed, or is the wrong bit width. Skipped, counted, and logged as
  `generation.phash_hash_unreadable`. The verdict now reports `window` (rows read) and
  `compared` (rows usable) as separate numbers, so a window of forty unreadable rows cannot
  look like forty comparisons. **Commit:** `1e23334`

### [Rule 2 - Critical] `run_gates` refuses a caption it cannot judge properly

- **Found during:** Task 2, wiring compliance into the gate pass.
- **Issue:** `run_gates` already accepted a `caption` parameter that nothing read. Wiring it
  raised two questions with no safe default: which platform (the disclosure rule is
  per-channel) and which asset record (there is no default blocked-term list).
- **Fix:** both raise `ValueError` rather than defaulting. A typo'd platform silently
  skipping the disclosure check is how D-49 gets disabled for the one channel that needs it,
  and a fallback term list would be a compliance control nobody maintains. **Commit:**
  `7a565fb`

### [Rule 1 - Bug] A test of mine that failed for its own reason

- **Found during:** Task 3. `test_the_tuning_constants_are_documented_as_defaults_not_facts`
  read back only the **last** line of each constant's comment block, so it missed a
  provenance note sitting four lines above the number and reported a correctly documented
  constant as undocumented.
- **Fix:** walk the whole contiguous comment block. Recorded rather than quietly amended,
  because a doc-guard that inspects the wrong region is the same class of defect as
  searching a region you did not delimit — the standing lesson 03-01 recorded.

## Design decisions worth carrying forward

**Compliance is not a sixth gate.** It lands in `qa_json` under its own key. `GATE_ORDER`
names five gates over the **media**; a caption is a different artifact and is not always
present when the media is judged. Padding the list with a gate that legitimately does not
apply would make `all_passed` fail every caption-less run, and the repair for that is always
to make the missing gate count as a pass — which is how a gate list rots. `all_passed` fails
on compliance whenever it **is** present.

**The safety rubric is built, not baked.** `build_safety_prompt` appends the asset record
verbatim at call time: the 18+ `creative_rule`, the `must_never_imply` list, and
`compliance.py`'s prose rules. A prompt that paraphrases a compliance record is a second copy
of it. Editing the yaml changes what the gate asks on the next call, with no code change and
no redeploy — and a test asserts every `must_never_imply` entry reaches the prompt.

**`contains_minor` has no override, proven structurally.** `_gate_safety` takes `**_`, so it
swallows anything; ten override-shaped kwargs (`force`, `override`, `allow_minor`,
`bypass`, `severity`, `confidence_threshold`, …) are each thrown at it with the flag True and
each ignored. A signature guard fails if such a parameter is ever *added*, so the behavioural
test cannot be defeated by making one of those names real.

**Degradation is visible, not silent.** When the asset record is absent, the safety gate uses
the generic rubric — it still asks all three questions, so it is a degradation and not a
bypass — and writes `asset_rules_loaded: false` into `qa_json`. The difference is queryable
rather than invisible.

## Evidence discipline

- **`[V]`, measured 2026-09-03:** both hazards blocked by live Haiku 4.5; the garbled/clean
  pair discriminating; the compliant control passing all three flags; 0.24 credits spent
  against a 0.24 dry-run estimate; balance 913.23 → 912.99.
- **`[M]`, and left as such:** `PHASH_DUPLICATE_DISTANCE = 5` and `AESTHETIC_MIN_SCORE = 6`
  remain priors under test. `PHASH_WINDOW = 40` is now documented as an engineering default
  with its reasoning ("roughly a month of daily posting") explicitly **not** derived from any
  measured audience-memory figure — there is no such figure in this project's evidence base.
  A test reads those comments back.
- **Not claimed:** that the live rubric's judgment is stable across model revisions. See
  coverage D8.
- **A number in the prompt I could not reproduce:** the brief said the balance was "~1132
  before 03-01's 0.36". The account reported **913.23** at the start of this plan, against
  03-01's recorded observation of 913.95 — so ~0.72 credits were spent between 03-01's
  summary and this plan by something outside it. Recorded rather than reconciled; the 0.24
  this plan spent is measured before and after and is not in doubt.

## Authentication Gates

None. The Higgsfield CLI was authenticated (precondition verified read-only at start:
`credentials.json` present, `health_check()` returned `higgsfield 1.1.24`), and the Anthropic
credentials were reachable by the Agent SDK. No token rotation occurred during any run.

## Known Stubs

| Stub | File | Reason / resolving plan |
|---|---|---|
| Video branch of the spec gate raises `ToolUnavailable` | `generation/qa_gates.py` | Inherited from 03-01, untouched here. **Plan 03-05** installs ffprobe. This is what keeps REQ-018 Partial. |
| `brand_color_match` is recorded but does not gate | `generation/qa_gates.py` | Deliberate, and tested as such. A palette judgment is soft and subjective, and 03-01 already learned what a gate that fires for reasons unrelated to publishability becomes — it gets widened until it never fires. Captured in `qa_json` for 03-04's layout work and the learning loop. Making it gate is a decision that needs evidence, not a default nobody chose. |
| `run_gates` bills a fixed `llm_cost_usd` per model call | `generation/qa_gates.py` | Inherited from 03-01. **Plan 03-06** meters it. |
| `generation/pipeline.py` does not yet pass `caption`/`platform`/`asset_slug` to `run_gates` | `generation/pipeline.py` | The wiring exists and is fully tested at the `run_gates` seam; `generate_variant` does not yet have a caption to pass — captions are written by the Copywriter, which is Phase 5. Passing `asset_slug` needs a slug lookup from `content_items.asset_id`, which belongs with the plan that first has a caption to route. Recorded so it is chosen rather than forgotten. |

None of these prevent this plan's goal. Both carried-forward traps are closed.

## Threat Flags

None. No new network endpoint, auth path, or trust-boundary schema change. The plan's own
register is covered: **T-03-09** (image violating rules its caption passes) by the two live
hazards; **T-03-10** (filter weakened to a subset copy) by the yaml-driven parametric sweeps
plus mutations A and E; **T-03-11** (over-aggressive substring matching) by the boundary work
and mutation B; **T-03-12** (a REVIEW hit silently dropped) by
`generation.compliance_review` and the fail-closed non-selection. **T-03-SC** holds — no
packages added.

## Self-Check: PASSED

All 8 created files verified present on disk (`hazard_minor.jpg` present locally and
correctly absent from git). All three commit hashes — `64b4e84`, `7a565fb`, `1e23334` —
verified in `git log`. Full non-slow suite re-run after the final task commit:
**1,152 passed, 0 failed**, against a 1,014 baseline (+138). The 6 new slow tests were run
live and pass; the 38 inherited slow tests were untouched by this plan and deliberately not
re-run.
