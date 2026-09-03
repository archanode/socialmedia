---
phase: 03-generation-pipeline
plan: 04
subsystem: generation
tags: [copywriter, sonnet, brand-kit, compositing, attribution, singular, req-025, req-002, d-49, d-51]

requires:
  - phase: 03-generation-pipeline
    plan: 01
    provides: "generation/pipeline.py generate_variant; build_generation_brief and its AST tripwire; compositing.py's native-canvas renderer; BrandKit dataclass"
  - phase: 03-generation-pipeline
    plan: 03
    provides: "generation/compliance.py check_caption with word-boundary matching and DENY/REVIEW tiers; run_gates' caption/platform/asset_slug parameters, built but unfed"
  - phase: 02-publish-path
    provides: "publish/guard.py's independent D-49 caption-disclosure enforcement; content_variants.caption_text from migration 002"
provides:
  - "generation/copy.py: one bounded Sonnet call producing a schema-validated CopySet, compliance-gated on the exact publishable string, with D-49 disclosure appended idempotently"
  - "generation/brand_kit.py: load_brand_kit that REFUSES rather than defaulting, with BrandKitIncomplete enumerating the operator's delivery list"
  - "Three publishing layouts (4:5 feed, 9:16 story, 1:1 square) sharing one renderer with the tracer"
  - "generation/attribution.py + migration 005: per-post Singular links on pcrid, cited from vendor docs"
  - "tests/test_no_text_render_bypass.py: REQ-025's DATA-FLOW half, derived from CopySet.model_fields"
  - "The caption actually reaching run_gates through generate_variant — 03-03's stub closed"
affects: [03-05, 03-06, publish, learning-loop]

actuals:
  tasks: 3
  commits: 5
---

# Phase 3 Plan 04: Machine copy, brand kit, per-post attribution

## Performance

**Suite: 1,285 passing non-slow, 44 deselected slow, 0 failing** (baseline 1,152 — **+133**).
No credits spent: this plan generates *text* and composites *existing* pixels.

## Task Commits

| Commit | What |
|---|---|
| `5e3ba0d` | machine-authored copy, gated by schema, compliance and D-49 |
| `7cb6b12` | close plan-check warning 5 — REQ-025's data-flow half |
| `33059d6` | the caption reaches the gate engine — 03-03's stub closed |
| `950045f` | brand kit loader and the three publishing layouts |
| `3261ea6` | per-post attribution, so Stage 6 can tell posts apart |

## The four controls on generated copy, none of which trust the model

`generate_copy` is **one bounded Sonnet call** — one prompt, one schema, one answer, no
tool loop — because CLAUDE.md makes stage 4 a deterministic workflow rather than
deliberation per post, and the cost of getting that wrong scales with post volume.

- the **schema** decides what counts as an answer; a failing response is dead-lettered
  (REQ-030), never crashed on and never half-used
- **`check_caption` judges the exact string that would be published.** DENY and REVIEW
  both dead-end with the verdict attached and the refused text kept, and **neither is
  retried** — a retry loop against a compliance filter terminates at whatever wording
  finally slips past it
- the **AI disclosure is APPENDED, not requested** (D-49). The prompt still asks, because
  a model-written sentence reads better, but the append is idempotent so remembering and
  forgetting produce identical output
- the **per-post brief is refused if it names a blocked term** — it is the only part of
  the prompt that is neither the record nor this module, and it lands in the permissive
  half where a model reads it as an instruction

The prompt is split into a permissive half and a delimited prohibition block, which is
what makes the positional test meaningful. "No blocked term anywhere in the prompt" is
the *wrong* property: quoting the record's own "never imply … wagering, betting, or 'the
house'" requires naming those words, and paraphrasing to avoid them would put a second,
softer copy of the compliance record in the prompt. The property worth defending is that
no forbidden word appears in the half telling the model what it MAY write.

`compliance.py` gained `load_asset_record` as the **single reader** of the asset yaml,
plus `may_lean_on` and `topics_off_limits`. `may_lean_on` is `_require`d rather than
defaulted: a prompt built only from prohibitions makes a model invent the positive half,
and the record's own `fair_play_and_opponents` rule is flagged HIGHEST EXPOSURE at
exactly that point.

## Warning 5 closed by demonstration, not argument

03-01's tripwire proves `build_generation_brief` is the only prompt constructor. It does
**not** prove no caller passes copy text INTO that choke point, and `_TEXT_RENDER_MARKERS`
is a fixed literal deny-list: a headline reading "Deal yourself in this Sunday" contains
none of its phrases, so passing it as `scene_prompt` sails through, reaches the image
model as a scene description, and comes back rendered as lettering.

A real violating call site was added to `pipeline.py` — the new test went red naming
`pipeline.py:205` while **all 56 tests in `test_generation_brief.py` stayed GREEN.** The
phrasing deny-list cannot see this, which is the entire reason the second control exists.

The forbidden-name set is **derived from `CopySet.model_fields`** rather than typed out,
so a new schema field is covered with no edit here — otherwise this would reproduce, one
layer up, the fixed-list problem it was written to compensate for. Eight synthetic
violations plus two negatives are checked in, because a checker that flags the legitimate
call site gets suppressed, and a suppressed control reads as covered.

## The brand kit refuses, and says what is missing

The failure this is built against is not a crash — it is the opposite. A loader that
SUCCEEDS with a default typeface when the brand font is absent renders every image,
errors nothing, and produces output that is off-brand in a way only a human holding a
style guide would catch, by which point it is published.

So `load_brand_kit` refuses, and **`BrandKitIncomplete` enumerates what is absent,
because that list is the operator's delivery request** and a list generated from the code
cannot drift from what the code looks for. Present-but-useless counts as missing: a
delivered `brand.yaml` with no palette hands compositing a dict whose every `.color()`
silently returns the default — the same off-brand-but-successful outcome, reached through
a file that IS there.

The palette is read from the kit directory, **not** from the asset record's
`known_palette_fragment`: the record's own `still_needed` block says that fragment is not
a palette, and silently upgrading a documented placeholder into the brand palette would
launder a known-incomplete value into a fact.

Layout text wraps, then shrinks, then **CLIPS at a floor** — clipping rather than
shrinking further because a visibly truncated headline is a defect a human spots
instantly and a 6px one is a defect nobody sees until it is published. Pillow draws
outside the canvas without complaint, so overflow otherwise yields a valid JPEG, a
passing spec gate, and a broken post.

## Per-post attribution: `pcrid`, cited not guessed

Verified against Singular's "Tracking Link Parameters" (article 360018879491, fetched via
the Zendesk Help Center API because the HTML sits behind a bot challenge). `pcrid` is
documented as "the ID of the creative", mapping to the reporting field `creative_id` —
the dimension Stage 6 groups by. The same page states granularity parameters can be
appended to a locked short link, so appending to the live bio link is the documented
mechanism.

**`_p` was considered and REJECTED.** The plan suggested defaulting to Singular's
passthrough parameter, but the same doc defines `_p` as feeding deep-link config — promo
codes, affiliate names. It rides into the app and is not a reporting breakdown, so a UUID
there is invisible to the exact report Stage 6 reads. `pcrn` is deliberately unset: one
post is one creative, its identity is the UUID, and a prettier second copy of that fact
drifts the first time a caption is edited.

**Still `[M]`, stated at the top of the module:** that THIS account's reporting exposes
`creative_id` as a groupable dimension on organic link traffic. The parameter is `[V]`
from vendor docs; that our plan and link type surface it in the Reporting API is a claim
about this account's configuration, settleable only by building a link, clicking it, and
reading the report back. **Do not read a working link as a working metric.**

## Deviations from plan

### [Rule 2] The migration is 005, not the planned 004
`004_capability_probes.sql` already exists from Phase 2. `db/migrate.py` applies files in
lexical order and records them by filename, so two 004s would apply in an order decided
by the rest of the name and both be tracked — confusing rather than broken, which is the
worse kind.

### [Rule 2] The attribution URL is stored, not recomputed on read
It is what was *published*. Rotate the base link or change the parameter and a recomputed
URL silently stops matching the one a human actually clicked — and the rows it fails to
match are historical installs that then attribute to nothing.

### [Rule 1] A schema guard fired and was discharged, not loosened
`test_schema_port`'s set-equality check on `content_variants` rejected `attribution_url`
as an undocumented column. That check exists so the schema stays described by its
specification, and an extension nobody wrote down is indistinguishable from drift — so
the name is recorded in `B5_SCHEMA` with its reasoning, rather than the assertion being
relaxed to a subset check.

## Mutation verification

| Mutation | Result |
|---|---|
| remove caption/platform/asset_slug from `generate_variant` (restores 03-03's stub) | **6 of 8 red**; the two green are the right two — `caption_text` persistence and the caption-less path |
| drop the D-49 disclosure injection | 1 red, and the failure came from `check_caption` — the second REQ-002 point doing its job |
| wrap-without-shrink | 3 red |
| stretch-instead-of-cover | 1 red |
| silent brand-kit loader fallback | 7 red |
| remove the CTA band clamp | **all 31 GREEN** — recorded in the code, because the clip already bounds the headline block and nobody should read that clamp as the reason the CTA survives |

## Execution note

Four consecutive HTTP 529s killed the executor mid-plan, the last of them after Task 3's
work was complete on disk but before it was committed. Tasks 1 and 2 committed normally.
Task 3 was verified and committed from the main session against the artifacts actually on
disk — the migration, `attribution.py`, and its tests were read before committing, and
nothing in this SUMMARY is reconstructed from narration.

## Carried forward

- **The credit pool is shared with manual Studio use** (operator-confirmed). Recorded in
  the asset record's `generation_budget.shared_pool` and committed separately as
  `7aa153d`, because a guard summing its own ledger will authorise spend against an
  already-drained pool. **03-06 owns the fix**: reconcile against the live vendor balance.
- **The Singular base link needs operator confirmation** — it is the one already live in
  the page bio, but "already live" and "deliberately chosen for this" are different
  claims. Flagged in the asset record under `attribution.base_url`.
