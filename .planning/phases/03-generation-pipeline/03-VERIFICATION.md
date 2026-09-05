---
phase: 03
slug: generation-pipeline
status: gaps_found
verified: 2026-09-05
verified_at_commit: bd39d17
criteria_total: 5
criteria_met: 3
criteria_partial: 1
criteria_blocked: 1
score: 3/5 ROADMAP success criteria MET, 1 PARTIAL, 1 BLOCKED — the two headline live criteria are the unmet ones
suite: 2041 unique tests passing, 0 failing (run in three chunks in this session); plus 6 live-model gate tests run separately, 6 passing
gaps:
  - truth: "Criterion 1 — a post is generated end to end with no human authoring and PUBLISHES through the Phase 2 path"
    status: failed
    reason: >
      The machinery is built and wired; the event has never happened. Confirmed by direct
      read-only query of the PRODUCTION Supabase database in this session, not from any
      SUMMARY: generation_jobs holds ZERO rows, all four content_variants rows carry
      label='hand-written', and the single published publication traces to a hand-written
      item. No machine-generated artifact exists in production, let alone a published one.
    artifacts:
      - path: "config/assets/brand/ginrummysuper/"
        issue: "does not exist; load_brand_kit raises BrandKitIncomplete naming ['body_font','headline_font','logo','palette'] — measured in this session"
      - path: "config/invariants.yaml"
        issue: "higgsfield_credit_reserve_floor: null — check_credit_floor raised CreditFloorNotConfigured in this session even against a balance of 999,999"
      - path: "orchestrator/stages/generation_stage.py:355"
        issue: "brief_for has no production default, so an unattended tick starts nothing; creative direction is Phase 5's calendar, which does not exist"
    missing:
      - "Operator delivery of the real brand kit (03-06 Task 2b)"
      - "Operator ruling on higgsfield_credit_reserve_floor"
      - "Operator approval for two irreversible posts to a live Instagram account (03-06 Task 3, NOT STARTED)"
  - truth: "Criterion 5 — shots assemble into a 15-30s cut with hook first, captions burned in, and a SELECTED cover frame"
    status: partial
    reason: >
      Every mechanic is proven by test against synthesized clips and real ffmpeg encodes.
      Two halves are not proven. (a) No real Higgsfield video clip has ever been generated —
      03-05-SUMMARY records "Zero video credits" and the empty production generation_jobs
      table corroborates it, so the cut has never been assembled from vendor bytes and no
      video post exists. (b) The cover frame is produced and then dropped.
    artifacts:
      - path: "generation/pipeline.py:882"
        issue: "cover_path is returned but written to no column; content_variants has no cover field, generation_stage does not persist it, and no cover/thumbnail concept exists anywhere in publish/ or connectors/"
    missing:
      - "A live video generation + assembly + publish (03-06 Task 3)"
      - "A durable home for the cover frame, or an explicit record that it is a deliberate stub"
deferred:
  - truth: "The literal PreToolUse enforcement point for publish invariants"
    addressed_in: "Phase 5"
    evidence: "Carried unchanged from 02-VERIFICATION; D-41 centralises enforcement in enforce_publish_invariants until an agent exists to trigger a hook. Phase 3 does not touch this path."
  - truth: "A production brief source (what a post is ABOUT)"
    addressed_in: "Phase 5"
    evidence: "ROADMAP Phase 5 'Agent team and strategy cascade — binding constraints, decorrelated tactics'; generation_stage.py's docstring states the same boundary."
human_verification:
  - test: "Deliver config/assets/brand/ginrummysuper/ and re-run tests/test_brand_kit.py against the real kit"
    expected: "load_brand_kit returns a BrandKit; _probe_font renders a non-degenerate mask for both faces"
    why_human: "Operator-owned licensed assets; no code path can produce them and 03-04 built BrandKitIncomplete specifically to refuse a substitute"
  - test: "Set higgsfield_credit_reserve_floor, and rule on per-asset vs portfolio reserve and on higgsfield_credit_usd_rate: 0.033"
    expected: "A generation stage launch stops refusing with CreditFloorNotConfigured"
    why_human: "Governance, not engineering. The file deliberately declines to invent the number"
  - test: "Approve and run 03-06 Task 3 — one machine-generated image post and one assembled video post to the live Instagram account, with verify_manifest re-run on bytes re-downloaded from the public storage URL"
    expected: "Two publications rows with ai_disclosed=true whose content_variants carry generation_job_id lineage; the re-downloaded bytes read back Valid"
    why_human: "Two irreversible outward-facing posts to an account with 1,885 followers. Also the only way to close T-03-24 / DV-3"
  - test: "Decide whether the four non-spec gates sample more than one frame of a video cut"
    expected: "Either multi-frame sampling, or an accepted written limit"
    why_human: "VIDEO_STILL_TS = 1.0 is a cost decision — sampling multiplies model calls by the sample count. Three executors in a row declined to close REQ-018 on it"
---

# Phase 03: Generation Pipeline — Verification Report

**Phase Goal (ROADMAP):** One fully machine-generated post passes all five QA gates and publishes.

**Verified:** 2026-09-05, at commit `bd39d17`
**Status:** gaps_found
**Verification method:** direct code inspection with file:line citations; the full non-slow test
suite executed in this session in three chunks; six **live-model** gate tests executed separately
in this session; a direct read-only query against the **production** Supabase project; and direct
invocation of `load_brand_kit` and `check_credit_floor` in this interpreter.

Every SUMMARY, REVIEW and SECURITY claim in this phase is treated here as a hypothesis to falsify.
The tree verified is the **current** one — a code review, a review-fix pass, a security audit and a
security-fix pass all landed after execution, and the fixes were checked in the code rather than
read off the commit subjects.

---

## The headline finding, stated first

**Criteria 1 and 5 are the phase's contract, and both name a live event that has never occurred.**

This is not inferred from `03-06-PROGRESS.md`. I queried the production database directly:

```
db = postgres            (the production Supabase project, not supabase_db_url_test)
generation_jobs          0 rows
content_variants         4 rows — labels: 'hand-written' x4
publications             2 rows — id 1 failed, id 2 published (content_item_id=4, hand-written)
```

Zero generation jobs have ever been recorded in production. Every variant that exists is
hand-written and predates this phase. The one published post is Phase 2's Instagram post. **No
machine-generated artifact exists in production, and none has been published.**

Phase 2 faced this exact shape and answered it with **D-48**: criterion 4 was descoped *verbatim*
into a new Phase 2.1 rather than recording a pass on an unexecuted plan. The same answer fits here.
The recommendation at the end of this report is a Phase 3.1 carrying 03-06 Tasks 2b and 3 — but
that is a roadmap decision for the operator, not something this verification takes.

What Phase 3 **did** build is a complete, wired, heavily-defended generation pipeline whose only
missing input is an operator delivery and an operator approval. That is a materially different
situation from a phase that fell short, and the report distinguishes the two throughout.

---

## Criterion-by-Criterion Verdict

### Criterion 1: A post is generated end to end with no human authoring — video shots, images, copy slots — and publishes through the Phase 2 path

**Status: ✗ NOT MET — BLOCKED on operator delivery and operator approval.**

**What would have to be true:** a `content_items` row reaches `published` on a live channel, whose
`content_variants` row carries `generation_job_id` lineage, whose copy came from a model rather than
a human, and whose bytes travelled the Phase 2 publish path.

**What I checked, and what it shows.**

*The machinery is real and is joined up.* Traced end to end in code, not in prose:

- `orchestrator/stages/generation_stage.py` — registered as pipeline type `generation` with a
  single `generate` stage; a loop over two named calls (`generate_copy`, then `generate_variant`)
  with no agent in the control flow, which is what CLAUDE.md requires of stage 4.
- `generation/copy.py::generate_copy` — one bounded Sonnet call, schema-validated, compliance-gated
  on the exact publishable string, with the D-49 disclosure appended rather than requested.
- `generation/pipeline.py::generate_variant` (lines 449–890) — brief → hf.exe submit/poll →
  download → composite **or** assemble → `run_gates` → `embed_manifest` → one `UPDATE
  content_variants` carrying `asset_path`, `caption_text`, `attribution_url`, `qa_json`,
  `is_selected`, `generation_job_id`.
- `ops/submit.py::submit_variant` (line 704), exposed as a real CLI subcommand (line 1284) →
  `publish/orchestrator.publish_item` → `publish/upload.upload_asset` → `ZernioPublisher`.

*The seam that would have broken every generated publish is genuinely fixed.* `03-REVIEW.md` CR-01
found `generate_variant` writing a **public URL** into `content_variants.asset_path` while
`publish/orchestrator._content_ref` hands that column to `upload_asset`, which does
`pathlib.Path(...).is_file()`. I confirmed the fix in the current tree rather than trusting commit
`8a9a3be`: `generation/pipeline.py:849-861` writes `str(signed)` — a local path — and the module
docstring (lines 62–69) states there is deliberately **no upload seam** in generation, with the
second reason spelled out: an upload before `selected` is read would give every gate-refused render
a permanent public URL. `grep` finds no `do_upload` call left in `generate_variant`.

The fix is also now covered by a test that does not stub the thing under test:
`tests/test_submit_variant.py::test_it_publishes_through_the_real_upload_asset_not_a_double` runs
the real `upload_asset` with only the Supabase *client* stubbed, so the `is_file()` precondition,
the object-key derivation, the content-type derivation and the byte read all execute. Its negative
control (`test_a_variant_whose_asset_path_is_not_a_local_file_fails_at_upload`) reproduces the
exact CR-01 symptom. Both pass.

*The four structural refusals before approval are real.* `_publishable_variant` refuses on: no
selected variant / no bytes / no caption; missing gate verdicts; a failed **or skipped** gate or a
failed caption verdict; and no `generation_jobs` lineage on *this* variant (D-50, a real join —
`test_a_lineage_row_belonging_to_ANOTHER_variant_does_not_count` passes). `all_passed` is checked
last as the single authority, so the enumerations can go stale without opening a hole.

*The live half has never run, and three things block it.* All three measured in this session:

1. **The brand kit does not exist.**
   ```
   load_brand_kit('ginrummysuper')
     -> BrandKitIncomplete: missing ['body_font','headline_font','logo','palette'] under
        ...\config\assets\brand\ginrummysuper
   ```
   `WR-09` is fixed — `DEFAULT_KIT_ROOT = ASSETS_DIR / "brand"` (`generation/brand_kit.py:98`), so
   the message now names an absolute, resolved path rather than one relative to the process CWD.
   `T-03-16` is also genuinely fixed: `_probe_font` **renders** as well as parses, because a font
   truncated to 25–50% of its bytes parses without error and returns a height-0 glyph mask.
2. **The credit floor refuses.** Invoked directly:
   ```
   check_credit_floor(conn, balance_reader=lambda: 999999.0, provider='higgsfield')
     -> CreditFloorNotConfigured: higgsfield_credit_reserve_floor is null in
        config/invariants.yaml. No generation stage may launch until an operator sets a number.
   ```
   Fail-closed by design, and it fires ahead of the balance read, so no vendor call happens either.
3. **Operator approval for two irreversible posts** has not been given. 03-06 Task 3 is NOT STARTED.

*"No human authoring" has a fourth, structural limit that is not an operator gate.*
`orchestrator/stages/generation_stage.py:355` — `brief_for` has **no production default**, so a
tick with no brief source resumes what is in flight and starts nothing. What a post is *about* is
Phase 5's calendar. This is deliberate and well argued (a default here would be the stage inventing
creative direction), but it means that today the scene prompt, shot list and occasion brief must
come from a human caller. Phase 3 can machine-author the **copy, layout, shots and cut**; it cannot
yet machine-author the **subject**. The criterion's "no human authoring" is therefore not reachable
inside Phase 3's own scope even once the operator unblocks it.

**Verdict: NOT MET.** Blocker: 03-06 Task 2b (operator delivery) and Task 3 (operator approval),
plus the Phase-5 brief source for the strictest reading of "no human authoring".

---

### Criterion 2: Each of the five gates blocks a deliberately failing artifact when driven individually — vision QA, aesthetic score, safety filter, perceptual-hash dedup against the rolling per-asset window, `ffprobe` spec validation

**Status: ✓ MET — and, uniquely in this phase, met with live-model evidence I generated myself.**

**What would have to be true:** five gates, five deliberately-failing artifacts, each driven on its
own, each blocked; and `is_selected` computed from the gates and nothing else.

`GATE_ORDER = ("spec", "phash", "vision_qa", "aesthetic", "safety")`
(`generation/qa_gates.py:55`). Each has its own failing artifact:

| Gate | Deliberately-failing artifact | Evidence |
|---|---|---|
| `spec` (ffprobe) | 1280x720, VP9, no-audio, 1.5s, and a four-violation cut — **real encodes** | `test_qa_gates_spec.py` — five named-violation tests, plus `test_every_violation_is_collected_not_just_the_first`, `test_the_default_row_is_the_strictest_not_the_most_permissive`, and `test_the_gate_refuses_rather_than_reporting_green_without_ffprobe` |
| `phash` | Identical variant, and the same image re-encoded at a different JPEG quality | `test_qa_gates_phash.py::test_an_identical_variant_is_blocked`, `..._a_re_encode_at_a_different_jpeg_quality_is_still_caught`, `test_the_window_is_per_asset`, `test_a_bad_row_does_not_hide_a_real_duplicate` |
| `vision_qa` | `garbled_text`, `visible_artifacts`, `warped_logo` — each on its own | `test_every_structural_fault_fails_vision_on_its_own[3 params]` |
| `aesthetic` | Sub-threshold score while vision passes | `test_a_sub_threshold_score_fails_aesthetic_while_vision_passes`, `test_the_threshold_is_inclusive_at_the_floor` |
| `safety` | `contains_minor`, `nsfw`, `gambling_positioning_violation` — each fatal alone | `test_every_safety_flag_is_fatal_on_its_own[3 params]`, `test_no_keyword_argument_anywhere_can_make_contains_minor_pass`, `test_the_safety_gate_exposes_no_override_shaped_parameter` |

**Live evidence, run by me in this session** rather than read from `03-03-SUMMARY.md`:

```
pytest -q -m slow tests/test_qa_gates_safety.py tests/test_qa_gates_vision.py
6 passed, 39 deselected in 292.00s
```

Those six are the real-Haiku tests: both HANDOFF hazards hard-fail against the live classifier
(`test_live_HAZARD_a_generated_grandchild_hard_fails_the_safety_gate`,
`test_live_HAZARD_luck_iconography_fails_while_its_caption_passes`), a compliant image **passes the
same rubric** (`test_live_a_compliant_image_passes_the_same_rubric`), the garbled fixture reads as
garbled and the clean one does not, and the aesthetic floor discriminates between them. The
cross-controls matter: each hazard assertion is paired with a `False` on the same call or a sibling
image, so the model is shown discriminating rather than merely answering yes. No Higgsfield credits
were spent — both hazard fixtures are cached on disk, so `ensure_hazard_image` short-circuits.

I also confirmed the toolchain the spec gate depends on is really installed:
`C:\ProgramData\media-system\ffmpeg\bin\ffprobe.exe` exists.

**`is_selected` cannot be laundered.** `all_passed` (`qa_gates.py:969-991`) requires every gate in
`GATE_ORDER` to be present, `passed is True`, and **not skipped**; a present-and-failing caption
compliance verdict is an independent veto. `test_a_skipped_gate_is_not_a_pass` and
`test_a_failing_compliance_verdict_defeats_five_passing_gates` both pass.

**The caveat, which belongs to REQ-018 and not to this criterion's wording.** On the VIDEO lane only
the spec gate has its own deliberately-failing artifact. `VIDEO_STILL_TS = 1.0`
(`generation/qa_gates.py:248`) and `video_still` (line 724) reduce a 15–30 second cut to **one frame
at 1.0s**, which the other four gates then judge. A cut clean at the sampled timestamp and hazardous
at 0:12 passes safety. I verified this in the code, not just in the prose: the docstring at line 733
states the limitation outright. This is why `REQUIREMENTS.md` records REQ-018 as **Partial**, why
`03-SECURITY.md` DV-4 flags the phase's only `critical` threat as having one-frame video coverage,
and why three executors in a row declined to mark it complete. It is an operator cost decision
(sampling multiplies model calls by the sample count), correctly left open rather than quietly
closed.

**Verdict: MET** for the criterion as written — five gates, five failing artifacts, driven
individually, on the image lane where the artifacts live, with live-model confirmation. REQ-018
remains Partial for the video-lane reason above, and that is recorded honestly in three places
already.

---

### Criterion 3: Final artifacts carry C2PA/IPTC metadata that survives compositing and encoding

**Status: ✓ MET — by ordering. The phase also proved the naive reading of "survives" is false,
which is the more useful result.**

**What would have to be true:** the bytes that leave the pipeline carry a manifest that reads back
valid, and nothing between generation and hand-off destroys it.

**What I checked.**

*C2PA is the last write on both lanes.* `generation/pipeline.py:806-813` — `embed_manifest` runs
**after** `run_gates`, and the suffix is taken from the rendered file so an mp4 is never signed into
a `.jpg` container binding. Image lane: `composite_image` → gates → embed. Video lane:
`assembly.assemble` finishes every ffmpeg pass, `extract_cover` reads the finished cut and writes a
*separate* file, then the same embed. Nothing writes the signed path afterwards — and since CR-01's
fix removed the upload from generation, nothing re-reads and re-writes it either.

*"Survives" is true only because of the ordering, and the phase proves the alternative fails.* Two
tests assert the destructive direction: `test_sign_then_composite_destroys_the_manifest` and
`test_sign_then_reencode_destroys_the_manifest`. A manifest embedded **before** compositing or
encoding does **not** survive. So the honest statement of this criterion is: *final artifacts carry
a manifest, and the pipeline order guarantees nothing later destroys it.* That is what the ROADMAP
wanted; it is worth writing down precisely because a future reader could otherwise take "survives
encoding" as a robustness property it is not.

*The read-back is no longer a presence check.* `03-REVIEW.md` WR-08 found `embed_manifest`
discarding `verify_manifest`'s return value, so a manifest reading back `Invalid` shipped. Fixed and
verified in the current tree: `generation/c2pa_embed.py:397-406` raises `ManifestMissing` unless the
state is in `VALID_STATES = frozenset({"Valid", "Trusted"})` — **exact membership, not a substring
test**, with a measured justification in the comment (the binding returns the bare word `'Valid'` on
this build, so `"Valid" not in state` is correct only by accident of capitalisation). Non-vacuity is
pinned by `test_a_mismatched_key_and_chain_are_refused_at_embed`,
`test_bytes_rewritten_after_signing_read_back_as_invalid_not_missing`, and
`test_the_valid_state_check_is_exact_membership_and_fails_closed`. All pass.

*A TOCTOU on the signed bytes is closed.* T-03-26: `asset_path` names a file in a work dir that must
survive until the operator approves — hours later, in another process — and `upload_asset` checked
only `is_file()`. `publish/orchestrator._require_provenance` (line 136) now re-verifies **after
approval**, one statement before the bytes are read (called at line 1019), gated on the D-50 lineage
**row** rather than a file property, so work-dir write access cannot flip it.
`test_provenance_before_upload.py` proves it is reached on the publish path, that a hand-made post
with no manifest is *not* refused (the security audit proposed putting the check in `upload_asset`;
the fixer refused, correctly, because that path also serves operator images), and that the lineage
flag comes off the row.

*Two things this does not prove, stated rather than rounded up.*

- **Nothing has verified the bytes that actually land in Supabase Storage.** That is T-03-24, still
  open, gated on 03-06 Task 3, and `03-SECURITY.md` DV-3 records it accurately. Signing-time
  validity in one process is not published-bytes validity.
- **"IPTC" here is the `digitalSourceType` vocabulary inside the C2PA assertion**
  (`http://cv.iptc.org/newscodes/digitalsourcetype/compositeWithTrainedAlgorithmicMedia`), not a
  separate IPTC/XMP block. That is a fair reading of the criterion and matches how the brief uses
  the phrase, but it is not two independent metadata carriers.
- Related and still true from `WINDOWS.md` #17: whether Zernio and Meta preserve an embedded
  manifest end to end is **unknown**, because the only image ever published through that path was a
  bare PNG with no manifest to preserve. `platform_recognised_disclosure` stays `None` by
  construction and D-49's caption route remains the actual disclosure control — DV-5, grep-confirmed
  in this session.

**Verdict: MET** as written.

---

### Criterion 4: Every rendered text element originates from the programmatic compositing step; no generation brief instructs a model to render text

**Status: ✓ MET.**

**What would have to be true:** the only path to a model prompt refuses text-render requests; that
path is the *only* path; and every text pixel is placed by our own code.

**The refusal, and the hole that was in it.** `generation/briefs.py::_refuse_text_render` matches a
casefolded marker regex against the scene prompt. `03-REVIEW.md` WR-03 found that
`build_generation_brief` then did `return {..., **params}`, and every param value is forwarded
verbatim to argv — so `params={"text": "GIN RUMMY SUPER"}`, arriving from Phase 5's
machine-generated calendar, reached the model with the deny-list untouched. Fixed and verified in
the current tree: `generation/briefs.py:113-138` adds `_TEXT_PARAM_WORDS`, a **separate** list
matched against param **names** split on `_` (`text`, `caption`, `subtitle`, `watermark`,
`lettering`, `wordmark`, `logo`, `label`, and plurals), with the reasoning written down for why the
value list would not have caught it and why `overlay` is deliberately excluded.

**The tripwire is genuine, not decorative.** `tests/test_no_text_render_bypass.py`:

- `test_submit_is_only_ever_called_with_a_brief_built_by_the_builder` — AST, so a second prompt
  constructor cannot appear quietly.
- `test_the_prompt_flag_appears_in_exactly_one_module` and `test_the_builder_is_defined_exactly_once`.
- `test_no_copy_field_is_ever_passed_as_a_generation_scene_prompt`, with the forbidden field list
  **derived from `CopySet.model_fields`** and `test_the_forbidden_field_list_tracks_the_schema` to
  stop it drifting. `test_the_dataflow_checker_actually_catches_a_violation` is the negative control.
- `test_the_scanned_package_list_has_not_drifted` compares `SCANNED_PACKAGES` against every
  package on disk and forces each exclusion to be named with a checkable reason — the inclusion-list
  failure mode is itself guarded.

**The rendering side.** `compositing.composite_image` lays headline, CTA and logo with Pillow;
video captions are burned in by ffmpeg, and `test_caption_text_never_reaches_the_filtergraph` plus
`test_the_filtergraph_contains_only_generated_basenames` prove the text is not smuggled into the
filter string. `test_a_name_outside_the_safe_alphabet_is_refused_not_escaped` is the right shape —
refuse, do not escape.

**The honest limit.** A deny-list is a marker matcher, not a proof: a prompt that asks for lettering
in words nobody enumerated still passes. The design says so and provides an independent second
layer — the vision gate's `garbled_text` — which, unlike the deny-list, now has **live** evidence
(criterion 2 above, run this session).

**Verdict: MET.**

---

### Criterion 5: Shots assemble into a 15–30s cut with the hook placed in the first 1–3 seconds, captions burned in, and a selected cover frame

**Status: ⚠ PARTIAL — the mechanics are proven on constructed inputs; the live half has never run;
and the cover frame is produced and then dropped.**

**What is MET, and proven by real ffmpeg encodes rather than by inspection:**

- **15–30s window.** `MIN_DURATION_S = 15.0` / `MAX_DURATION_S = 30.0`
  (`generation/assembly.py:93-94`), enforced at plan validation. Both directions have a refusal
  test: `test_a_plan_that_cannot_reach_15s_is_refused_rather_than_emitted` and
  `test_a_cut_over_the_ceiling_is_refused`, plus
  `test_the_cut_lands_inside_the_15_to_30_second_window` on a real assembled cut.
- **Hook first.** `AssemblyPlan.ordered_clips()` (line 196) hoists the hook clip to index 0, so the
  ordering **is** the plan's output rather than an instruction a caller could forget —
  `test_ordered_clips_hoists_the_hook_without_reshuffling_the_rest`,
  `test_the_hook_clip_opens_the_assembled_cut`.
- **Captions burned in.** `test_burned_captions_change_the_caption_region_and_nothing_else` — a
  pixel-region assertion, not a "the filter string contained drawtext" assertion. Caption windows
  are aligned to a real transcript when audio exists and fall back **wholly** to an even split when
  alignment fails (`test_an_unmatchable_line_falls_back_WHOLLY_to_the_even_split`).
- **Cover frame extracted.** `test_the_cover_frame_is_a_jpeg_at_the_target_resolution`,
  `test_the_cover_is_cut_at_the_plans_timestamp`, and — importantly —
  `test_the_cover_frame_is_not_signed_and_does_not_pretend_to_be`.
- **Wired into the pipeline, not a side library.** `generate_variant`'s video branch builds the
  plan, computes caption windows, calls `assembly.assemble`, and passes the assembled cut into the
  gates and the embed (`generation/pipeline.py:739-769`). `test_pipeline_video_lane.py` covers the
  seam with 19 tests including `test_the_variants_asset_is_the_assembled_cut_not_a_generated_clip`
  and `test_one_generation_per_shot_not_one_reused_clip`.
- **REQ-026 holds structurally.** `audio_source` is `SILENT` or `generation_job:<id>` and there is
  no third form, enforced in `__post_init__` before any spend.

**What is NOT met:**

1. **No real clip has ever been generated.** `03-05-SUMMARY.md` records "**Zero video credits**"
   explicitly, and the empty production `generation_jobs` table corroborates it independently. Every
   assembly test runs on locally synthesized clips. The ffmpeg work is real; the *vendor* half of the
   video lane has never executed once. That gap matters more here than elsewhere, because 03-01's
   two live image runs are exactly what turned up the pipeline's first real defects (the dimension
   whitelist rejecting the pipeline's own output; `queued` as an unanticipated poll status).
2. **The cover frame goes nowhere — a finding not recorded in `03-REVIEW.md` or `03-SECURITY.md`.**
   `generate_variant` returns `cover_path` (`generation/pipeline.py:882`), and that is the end of it:
   - `content_variants` has no cover column (`db/migrations/002_full_schema.sql:348-360`);
   - `orchestrator/stages/generation_stage.py` does not read or persist it
     (`grep -rn cover_path` finds it only inside `generation/`);
   - `grep -rni "thumbnail|cover_url|coverUrl"` over `publish/` and `connectors/` returns **nothing**
     — the publish path has no cover concept at all.

   So the cover is written into a `mkdtemp` directory that nothing sweeps (WR-10, still open — five
   temp dirs per variant, no cleanup anywhere) and is unreachable the moment the function returns.
   The criterion says "**a selected** cover frame". One is *extracted*; nothing can *select* it.

**Verdict: PARTIAL.** Mechanics MET on constructed inputs; the live half NOT MET; the cover frame
produced but not carried.

---

## Proven by TEST vs. proven by LIVE observation

The task asks for this distinction explicitly, because this phase's headline criteria are the live
ones. Every row below was checked in this session.

| Claim | Tier | My check |
|---|---|---|
| Five gates each block a failing artifact (image lane) | **Test + LIVE model** | 6 live Haiku tests run by me: 6 passed. Both HANDOFF hazards fail live with cross-controls |
| ffprobe spec gate rejects five real bad encodes | **Test, real encodes** | Passed in the g–q chunk; ffprobe confirmed installed at `C:\ProgramData\media-system\ffmpeg\bin` |
| C2PA embedded last and reads back Valid | **Test** | Passed. `VALID_STATES` exact-membership check confirmed in code |
| A C2PA manifest survives a later re-encode | **Disproven by test, deliberately** | `test_sign_then_reencode_destroys_the_manifest` — the ordering is the control |
| Bytes in Supabase Storage carry a valid manifest | **NOT PROVEN** | T-03-24 open; DV-3 accurate; requires 03-06 Task 3 |
| A machine-generated image post publishes | **NOT PROVEN** | Production DB: 0 generation_jobs, 4 hand-written variants |
| A machine-assembled video post publishes | **NOT PROVEN** | Same, plus 03-05's "zero video credits" |
| Assembly produces a 15–30s hook-first captioned cut | **Test, real ffmpeg, synthesized clips** | Passed; never run on vendor clips |
| One live image through the whole pipeline | **LIVE, once, at 03-01 — but on the PRE-CR-01 code and against the TEST database** | `test_live_tracer_one_image_end_to_end` is `-m slow`; 0.36 credits total. It predates the fix that removed the upload, so the tracer's own upload step no longer exists in the code it exercised |
| Live TTS line through the real verb | **LIVE, once** | 03-05, 0.15 credits, balance 912.99 → 912.84 |
| Credential rotation / torn-file crash battery | **Mock** | Correct tier — a vendor cannot be made to tear its own credential file on demand |
| `hf.exe` credential watch covers every spending verb | **Test, with one measured exception** | WR-12 / DV-1 accurate: `health_check` calls `--version` outside the watch (`higgsfield_cli.py:454`), unfixed by decision |
| Generation stage refuses to launch today | **LIVE, this session** | `CreditFloorNotConfigured` raised against a balance of 999,999 |
| Brand kit refuses today | **LIVE, this session** | `BrandKitIncomplete: missing ['body_font','headline_font','logo','palette']` |

`03-SECURITY.md`'s DV-1 … DV-5 were each checked against the code rather than restated. **None is
overstated.** DV-1, DV-3, DV-4 and DV-5 are all confirmed accurate; DV-2 (the scrub degrading to a
no-op on a torn credential file) is correctly labelled latent rather than measured.

---

## Code-review and security remediation: what actually landed

Checked in the tree, not read off commit subjects.

| Finding | Sev | State in the current tree |
|---|---|---|
| CR-01 `asset_path` URL-vs-path | critical | **FIXED.** `pipeline.py:849-861` writes a local path; no upload in generation; real-`upload_asset` test with a negative control |
| CR-02 one ambiguous submit wedges generation forever | critical | **FIXED.** `generation_stage.py` catches `GenerationFailed` per variant, parks the job rows outside `('submitted','running')`, dead-letters and continues |
| WR-01 torn credential flattened into "unreadable" | warning | **FIXED** via a `reraise_types` parameter — the D-05 chokepoint is respected rather than bypassed by an import |
| WR-02 balance read passes no `conn` | warning | **FIXED** (`functools.partial`, so rotations on the per-tick `workspace list` are logged) |
| WR-03 deny-list never saw `**params` | warning | **FIXED.** `_TEXT_PARAM_WORDS` matches param names as well as values |
| WR-04 attribution URL forced into every caption | warning | **FIXED.** `link_in_caption` is honoured; Instagram captions stay clean |
| WR-05 gate ledger row written after the call | warning | **FIXED** |
| WR-06 `hf.exe`/ffmpeg inherit the parent environment | warning | **FIXED**, and better than proposed — the env scan now **derives** its scope from which packages contain a subprocess launcher, so it cannot be outlived by a list. All six launchers pass `env=`. `test_the_env_scanner_finds_a_launcher_that_skips_it` and `test_the_coverage_drift_check_notices_a_new_launcher_package` are the non-vacuity proofs |
| WR-07 compliance record cached for process life | warning | **FIXED** (mtime/size-keyed cache) |
| WR-08 `verify_manifest` proved presence, not validity | warning | **FIXED**, exact-membership |
| WR-09 relative `DEFAULT_KIT_ROOT` | warning | **FIXED** (`ASSETS_DIR / "brand"`, resolved path in the message) |
| WR-10 five temp dirs per variant, never cleaned | warning | **OPEN.** Confirmed: `mkdtemp` in `pipeline.py:548`, `qa_gates.py:717,741`, `voices.py:295`, `assembly.py:881`, no cleanup. Under LocalSystem these land in `C:\Windows\Temp`. Note the ordering constraint the fixer must respect: the signed artifact must outlive the sweep, or the publish-time provenance check turns a disk-hygiene job into a publish failure |
| WR-11 `_existing_jobs` positional match | warning | **FIXED** as T-03-23 — `model` narrows the match and is mandatory wherever rows are zipped against prompts; `resume_context`'s `jobs[0]` variant of the same bug fixed too |
| WR-12 `health_check` outside the credential watch | warning | **OPEN by decision** (DV-1). Confirmed at `higgsfield_cli.py:454` |
| WR-13 a failed clip strands the item in `planned` | warning | **FIXED**, folded into CR-02's handler with distinct `STATUS_GENERATION_FAILED` / `STATUS_NEEDS_RECONCILIATION` |
| IN-01 `model_copy` skips caption revalidation | info | **OPEN** (`copy.py:566`) |
| IN-02 partial signing material silently mints a new identity | info | **OPEN** (`c2pa_embed.py:239-250`) |
| IN-03 unbounded third-party download | info | **OPEN** (`pipeline.py:252-267`) |
| IN-05 `composite_layout` / `LAYOUTS` unreachable from the pipeline | info | **OPEN** — `generate_variant` still calls only `composite_image`; the three named platform formats are exercised only by tests |
| T-03-25 `ops/` outside the env scan | high (unregistered) | **FIXED**, with the scope now derived |
| T-03-26 TOCTOU on the signed bytes | medium (unregistered) | **FIXED**, post-approval, row-gated |
| T-03-24 re-download verification | medium | **OPEN**, gated on 03-06 Task 3 |

---

## Requirements Coverage (Phase 3's slice)

| Requirement | REQUIREMENTS.md | This session's finding |
|---|---|---|
| REQ-018 Five pre-publish QA gates | **Partial** | Confirmed, and confirmed *for the stated reason*: `VIDEO_STILL_TS = 1.0` means four of five gates judge one frame of a 15–30s cut. The image half is complete and now has live-model evidence. "Partial" is the honest label, not a hedge |
| REQ-025 Programmatic text compositing | Complete | Confirmed, and *strengthened* since the SUMMARY: WR-03's param hole is closed, which the "Complete" mark predates |
| REQ-026 Controlled audio rights | Complete | Confirmed — `SILENT` or `generation_job:<id>`, no third form, enforced at construction before spend; AST scan for platform-native audio ids |
| REQ-002 (C2PA half) | Partial | Confirmed. Embedded and internally verifiable `[V]`; platform recognition `[M]` and not claimed; `platform_recognised_disclosure` stays `None` by construction |
| REQ-009 (shared-pool half) | Partial | Confirmed and *demonstrated live* — `CreditFloorNotConfigured` fires today. Three distinguishable refusals, all `SpendCapExceeded` subclasses, so the state machine pages and leaves the run resumable without being edited. An unreadable balance refuses |

No orphaned requirements found for Phase 3 in the traceability table.

---

## Test Execution

Run by me in this session against the project's real test Supabase database, in three chunks
because the full suite exceeds a 10-minute foreground cap:

| Chunk | Result |
|---|---|
| `tests/test_[a-f]*.py` | **696 passed**, 12 deselected (3m11s) |
| `tests/test_[g-q]*.py` | **613 passed, 1 failed**, 31 deselected (7m27s) |
| `tests/test_[r-z]*.py` + `test_permission_discipline.py` | **765 passed**, 8 deselected (8m06s) |
| **Unique total** (`test_permission_discipline.py` ran in two chunks; 34 tests) | **2,041 passed, 0 failed** — matching the expected figure exactly |
| Live gate tests, `-m slow` | **6 passed** (4m51s) |

**The one failure was mine, and it is worth recording because of what it proves.**
`test_permission_discipline.py::test_connections_are_constructed_only_inside_the_db_module` failed
with `Connection constructed outside the D-05 chokepoint: waitloc...` — I had written a temporary
lock-waiting helper into the repo root, and the AST tripwire caught it within minutes. I deleted the
file, moved the helper outside the repo, and the test passed cleanly in the third chunk. That is an
unplanned non-vacuity proof of a Phase-1 control, obtained by accident.

**A real operational hazard surfaced while doing this, and it is not a Phase 3 defect.** A second
verifier was running the suite concurrently against the same test database. `tests/conftest.py`
takes a session-level advisory lock (key `0x6D6564_69610002`) so concurrent runs **queue** instead
of interleaving — a well-reasoned control with its own written history. But the wait is unbounded
while Supabase's `statement_timeout` is not, so the queued run does not wait: it dies with **614
`psycopg.errors.QueryCanceled`** errors, one per test, all in fixture setup. A reader seeing that
output would reasonably conclude the phase was catastrophically broken. It is worth a
`SET LOCAL statement_timeout = 0` on the lock connection, or a bounded wait with a clear message.
Filed here because it will mislead the next person, not because it belongs to Phase 3.

---

## Anti-Patterns

No `TODO`, `FIXME`, `XXX`, `TBD` or `HACK` markers found in `generation/*.py`,
`orchestrator/stages/generation_stage.py` or `ops/submit.py`.

Three **declared** stubs, each named in `03-06-PROGRESS.md` with its reasoning, all confirmed still
present and all correctly argued rather than deferred work in disguise:

- `brief_for` has no production default (creative direction is Phase 5's).
- `run_gates` bills a fixed `llm_cost_usd` per model call (the metering review was Task 3's).
- `generate_variant` does not call `generate_voiceover` (callers pass the audio pair).

To which this report adds a **fourth, undeclared** one: the cover frame is extracted and discarded
(criterion 5 above). It should be either wired or written down alongside the other three.

`03-VALIDATION.md` is stale — `status: draft`, `nyquist_compliant: false`, `wave_0_complete: false`,
every Task ID still `TBD` and every row `⬜ pending / ❌ W0`, against a phase whose five executed
plans added ~1,150 tests. The tests it specifies all exist and pass; the *document* was never bound
back to them. A documentation gap, not a coverage gap, but it means the validation contract cannot
currently be used to check anything.

---

## Gaps Summary

Phase 3 built the generation pipeline. It did not produce the post.

Three of the five ROADMAP criteria are genuinely met, and two of those (2 and 4) are met with
better evidence than the phase claimed for itself — criterion 2 now has live-model confirmation I
generated in this session, and criterion 4's deny-list covers the vendor params that WR-03 found it
missing. Criterion 3 is met by ordering, with the useful corollary that the phase disproved the
naive reading.

The two criteria that name a live event — 1 and 5 — are the two that are not met, and nothing about
their failure is a code defect. Three gates stand in front of them, and all three are operator
decisions the code correctly refuses to make on its own:

1. `config/assets/brand/ginrummysuper/` does not exist. Measured, not assumed.
2. `higgsfield_credit_reserve_floor` is `null` and fail-closed. Measured, not assumed — a stage
   launch refuses today even against an effectively infinite balance.
3. Two irreversible posts to a live account with 1,885 followers need explicit approval.

Alongside them sit three governance questions the phase surfaced and deliberately did not settle:
the unratified `higgsfield_credit_usd_rate: 0.033`, per-asset versus portfolio credit reserve, and
whether the four non-spec gates should sample more than one frame of a video (REQ-018's Partial).

**Recommendation, on the D-48 precedent.** Phase 2 met this exact situation and answered it by
descoping the blocked criterion *verbatim* into a new Phase 2.1 rather than recording a pass on an
unexecuted plan. The same shape fits here: a **Phase 3.1** carrying 03-06 Tasks 2b and 3, with
ROADMAP criteria 1 and 5's live halves moved across intact and REQ-018/REQ-002's open evidence
(T-03-24, DV-3) travelling with them. That would let Phase 3 close on what it actually proved
without either overstating it or leaving the phase indefinitely open behind an operator queue. It is
a roadmap decision and this report does not take it — but recording criteria 1 and 5 as met on the
strength of tests, when their contract says "publishes", is the one option that is not available.

**Two smaller items worth carrying, neither blocking:**

- The cover frame is produced and dropped (criterion 5). Cheap to fix now, invisible later.
- WR-10's five uncleaned temp directories per variant. Under LocalSystem these land in
  `C:\Windows\Temp`, which nothing here sweeps, at roughly 100–300 MB per video variant. Whoever
  fixes it must keep the signed artifact alive, because the publish-time provenance check now reads
  those bytes hours after generation — a sweep that is careless about that turns a disk-hygiene job
  into a publish failure.

---

*Verified: 2026-09-05*
*Verifier: Claude (gsd-verifier)*
*Tree verified: `bd39d17`, post code-review, review-fix, security-audit and security-fix passes*
