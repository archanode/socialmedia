---
phase: 3
slug: generation-pipeline
# status lifecycle: draft (seeded by plan-phase) → validated (set by validate-phase §6)
status: validated
nyquist_compliant: true
wave_0_complete: true
created: 2026-09-03
bound_to_artifacts: 2026-09-05
---

# Phase 3 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.
> Seeded by `/gsd:plan-phase 3` from `03-RESEARCH.md` § Validation Architecture,
> amended by the 2026-09-03 plan-check revision (finally-block credential watch,
> wired video lane, fake-grounding key-set test) and `03-TOOLING-PROBE.md`.
>
> **Bound back to executed artifacts on 2026-09-05.** Until then this file still read
> `status: draft` with every Task ID `TBD` and every row `⬜ pending / ❌ W0`, against five
> executed plans and roughly 1,150 added tests — a document that could not be used to check
> anything, which is what `03-VERIFICATION.md` found. What follows is measured, not asserted:
> every file was collected, every count comes from `pytest --collect-only`, and every green
> mark comes from a run recorded under **Measured Results** below. The one row that is NOT
> green is not green here either.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest with `asyncio_mode = "auto"`, `slow` marker for live-CLI / live-Haiku / network tests |
| **Config file** | `pyproject.toml` `[tool.pytest.ini_options]` (VERIFIED) |
| **Quick run command** | `.venv/Scripts/python.exe -m pytest tests/test_<file>.py -x -q` |
| **Full suite command** | three chunks — `tests/test_[a-f]*.py`, `tests/test_[g-q]*.py`, `tests/test_[r-z]*.py`. A single `tests/` run exceeds the 10-minute foreground cap and is no longer usable as one command |
| **Baseline at phase start** | 887 non-slow (HANDOFF 2026-08-31) |
| **Collected now** | **2,092** total; 51 `slow` deselected → **2,041 non-slow**. Phase 3's 24 files account for **742** of them |
| **Measured runtime** | targeted single file 2–20s · non-slow suite ~14–19 min across three chunks · the six live-model gate tests ~5 min and a few cents |
| **Test database** | `supabase_db_url_test`, a SEPARATE Supabase project (G-02-1). `tests/conftest.py` refuses to run if it resolves to production, and takes a cross-process advisory lock so two concurrent runs queue rather than truncating each other |

---

## Sampling Rate

- **After every task commit:** targeted quick command for the file(s) touched. This is the
  <60s loop; the full suite is not and was never going to be.
- **After every plan wave:** the three-chunk non-slow suite.
- **Before `/gsd:verify-work`:** three-chunk non-slow suite green, plus the live-model gate
  tests run separately (`-m slow` on the two `qa_gates` files).
- **Max feedback latency:** 60 seconds for the **targeted** command. The full non-slow suite
  measures ~14–19 minutes and the original "60 seconds for non-slow" line was already false
  by Wave 2; it is corrected here rather than left as a target nobody was meeting.
- **Continuity rule:** no 3 consecutive tasks without an `<automated>` verify — held; every
  task below carries one.

---

## Per-Task Verification Map

Task IDs are `<plan>/T<n>`, bound to the `<name>Task n: …</name>` elements in the plan files.
Counts are from `pytest --collect-only` on 2026-09-05.

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| 03-01/T3 | 03-01 | 1 | REQ-025 | T-03-03 | `build_generation_brief` refuses every text-render marker; AST tripwire proves it is the only prompt construction site | unit + static | `pytest tests/test_generation_brief.py tests/test_no_text_render_bypass.py -x -q` | ✅ 77 + 27 | ✅ green |
| 03-04/T1 | 03-04 | 3 | REQ-025 | T-03-03 | No CopySet/caption/headline/cta value is ever passed as `scene_prompt` (data-flow closure of the marker-list gap) | static | `pytest tests/test_no_text_render_bypass.py -x -q` | ✅ 27 (extended) | ✅ green |
| 03-01/T3 | 03-01 | 1 | REQ-009 | T-03-04 | Every generation submit writes `cost_ledger` BEFORE the platform call; over-cap ledger refuses before any subprocess | unit | `pytest tests/test_generation_cost_ledger.py -x -q` | ✅ 10 | ✅ green |
| 03-01/T2 | 03-01 | 1 | REQ-002 (C2PA) | T-03-05 | Composite-then-sign reads back Valid; sign-then-Pillow-re-encode yields ManifestNotFound (probe §4 mechanism — cannot pass vacuously) | unit | `pytest tests/test_c2pa_embed.py -x -q` | ✅ 11 | ✅ green |
| 03-05/T2 | 03-05 | 3 | REQ-002 (C2PA, encoding half) | T-03-05 | Signed assembled mp4 verifies; signing before an ffmpeg re-encode yields ManifestNotFound | unit | `pytest tests/test_assembly.py -x -q` | ✅ 27 | ✅ green |
| 03-01/T2 | 03-01 | 1 | credential lifecycle | T-03-01/T-03-06 | After-snapshot comparison runs in `finally` — detection fires even when hf.exe raises; torn file pages | unit | `pytest tests/test_generation_tracer.py -x -q -m "not slow"` | ✅ 19 (1 slow) | ✅ green |
| 03-02/T2 | 03-02 | 2 | credential lifecycle | T-03-06/T-03-07 | Full crash battery: raising fn + rotated file logs the event; raising fn + torn file surfaces chained error; leak-scan finds no raw token anywhere | unit | `pytest tests/test_higgsfield_credential_watch.py -x -q` | ✅ 21 | ✅ green |
| 03-02/T1 | 03-02 | 2 | fake grounding (D-10) | T-03-08 | Fake's emitted key set ⊆ live-observed fixture keys (enumerated PLACEHOLDER excepted) — invented fields fail the test | structural | `pytest tests/test_fakes.py tests/test_higgsfield_cli.py -x -q` | ✅ 161 + 22 | ✅ green |
| 03-03/T2 | 03-03 | 2 | REQ-018 (gates 1+2) | — | Garbled-text artifact fails vision QA; sub-threshold render fails aesthetic; two distinguishable verdicts from one call | unit + slow live | `pytest tests/test_qa_gates_vision.py -x -q` | ✅ 19 (3 slow) | ✅ green (incl. 3 live) |
| 03-03/T2 | 03-03 | 2 | REQ-018 (gate 3) | T-03-09 | Minor-depicting generated image hard-fails (no override); luck-iconography image with clean copy fails as gambling positioning | slow live | `pytest tests/test_qa_gates_safety.py -x -q -m slow` | ✅ 26 (3 slow) | ✅ green (incl. 3 live) |
| 03-03/T3 | 03-03 | 2 | REQ-018 (gate 4) | — | Near-duplicate (incl. re-encoded) caught against the rolling per-asset window; other-asset duplicate passes | unit | `pytest tests/test_qa_gates_phash.py -x -q` | ✅ 16 | ✅ green |
| 03-05/T2 | 03-05 | 3 | REQ-018 (gate 5) | — | 1280x720 and non-H.264 artifacts rejected with named violations against the hard-coded spec table | unit | `pytest tests/test_qa_gates_spec.py -x -q` | ✅ 15 | ✅ green |
| 03-03/T1 | 03-03 | 2 | compliance filter | T-03-10/T-03-11 | Word-boundary matching (bet≠better, stake≠mistake); yaml-driven parametric DENY; REVIEW tier for convert/redeem/exchange; FB caption disclosure required | unit | `pytest tests/test_compliance_filter.py -x -q` | ✅ 85 | ✅ green |
| 03-04/T1 | 03-04 | 3 | REQ-002 (D-49) | T-03-14 | Facebook caption disclosure structurally injected; DENY/REVIEW copy dead-ends, never returned usable | unit | `pytest tests/test_generation_copy.py -x -q` | ✅ 35 | ✅ green |
| 03-04/T3 | 03-04 | 3 | D-51 attribution | T-03-15 | Per-post link deterministic, UUID exactly once; unset base link raises typed, never a broken link | unit | `pytest tests/test_attribution.py -x -q` | ✅ 31 | ✅ green |
| 03-04/T2 | 03-04 | 3 | REQ-025 (render half) | T-03-03 | Brand kit refuses an incomplete kit by name; compositing lays out headline/CTA/logo against the real fonts | unit | `pytest tests/test_brand_kit.py tests/test_compositing.py -x -q` | ✅ 31 + 31 | ✅ green *(against the FIXTURE kit — see Manual-Only)* |
| 03-05/T1 | 03-05 | 3 | toolchain acquisition | — | ffmpeg/ffprobe acquired to the machine-scoped path by hash; a hash mismatch extracts nothing; every failure is typed and names the manual fallback | unit | `pytest tests/test_ffmpeg_install.py -x -q -m "not slow"` | ✅ 16 (1 slow) | ✅ green |
| 03-05/T3 | 03-05 | 3 | REQ-026 | T-03-19 | Audio is generation_jobs-traced or explicit SILENT — no third path; static scan finds no platform-native audio id anywhere | unit + static | `pytest tests/test_audio_rights.py -x -q -m "not slow"` | ✅ 12 (1 slow) | ✅ green |
| 03-05/T2 | 03-05 | 3 | criterion 5 wiring | — | kind=video branch of generate_variant: submit/poll per clip → assemble (hook-first, 15–30s, captions, cover) → C2PA → gates, asserted by seam call order, not by "the output is an mp4" | integration | `pytest tests/test_pipeline_video_lane.py -x -q` | ✅ 18 | ✅ green |
| 03-04/T1 | 03-04 | 3 | caption seam | T-03-10 | The copywriter's caption reaches `run_gates` and lands in ONE `qa_json` with the picture's verdict | integration | `pytest tests/test_pipeline_caption_seam.py -x -q` | ✅ 8 | ✅ green |
| 03-06/T1 | 03-06 | 4 | REQ-014 shape | T-03-23 | Crash after submit resumes from `generation_jobs` on the next tick; fake submit count stays 1 | integration | `pytest tests/test_generation_stage.py -x -q` | ✅ 27 | ✅ green |
| 03-06/T2 | 03-06 | 4 | REQ-018 enforcement / D-50 | T-03-21 | `submit_variant` refuses unselected, gate-incomplete, safety-failed, or non-generated-lineage variants | unit | `pytest tests/test_submit_variant.py -x -q` | ✅ 25 | ✅ green |
| 03-06/T3 | 03-06 | 4 | criteria 1+3+5 **live** | T-03-24 | Image AND assembled video posts publish live; `verify_manifest` passes on RE-DOWNLOADED storage bytes of both | slow live | `pytest tests/test_generation_stage.py -x -q -m slow` | ✅ (file exists) | **⬜ NOT RUN — blocked** |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

### The one row that is not green, and why it must stay that way

**03-06/T3 has never executed.** It is blocked on three operator items, all measured rather
than assumed by `03-VERIFICATION.md`:

1. `config/assets/brand/ginrummysuper/` does not exist — `load_brand_kit` raises
   `BrandKitIncomplete` naming `['body_font','headline_font','logo','palette']`.
2. `higgsfield_credit_reserve_floor: null` — `check_credit_floor` refuses today even against
   a balance of 999,999.
3. Two irreversible posts to a live account with 1,885 followers need explicit approval.

Production `generation_jobs` holds **zero** rows and all four `content_variants` rows carry
`label='hand-written'`. ROADMAP criterion 1 is **failed** and criterion 5 is **partial**, and
nothing in this document upgrades either. Marking this row green on the strength of the
non-live tests is the one option that is not available.

### Post-phase additions, recorded so the map stays true

`03-VERIFICATION.md` found a fourth, undeclared stub that no plan task covered: the assembled
cut's cover frame was extracted and then dropped, so criterion 5's "a **selected** cover frame"
had nothing to select. Fixed after the phase by migration `009_variant_cover_path.sql` plus a
persist in `generation/pipeline.py`, covered by
`tests/test_pipeline_video_lane.py::test_the_cover_frame_is_persisted_on_the_variant_row`.
Recorded here rather than folded into 03-05/T2, because it was not that task's coverage and
pretending otherwise would hide that verification, not planning, is what caught it.

Three declared stubs remain open and are NOT covered by anything above, by design:
`brief_for` has no production default (Phase 5 owns creative direction); `generate_variant`
does not call `generate_voiceover` (callers pass the audio pair); and `run_gates` still bills a
fixed `llm_cost_usd` per model call rather than metering the SDK's reported cost — the same
defect `research/tagging.py` was corrected for on 2026-09-05, still standing here.

---

## Wave 0 Requirements

All complete — every file exists, is collected, and is green.

- [x] `tests/test_generation_brief.py` (77), `tests/test_no_text_render_bypass.py` (27) — REQ-025 gate + AST tripwire (03-01), extended with the CopySet data-flow assertion (03-04)
- [x] `tests/test_generation_cost_ledger.py` (10) — REQ-009 generation call sites
- [x] `tests/test_c2pa_embed.py` (11) — probe-recipe chain signing, composite-then-sign / sign-then-composite pair
- [x] `tests/test_generation_tracer.py` (19) — tracer e2e (live, slow) + non-slow unit paths
- [x] `tests/test_higgsfield_credential_watch.py` (21) + `tests/test_higgsfield_cli.py` (22) — finally-semantics battery, fail-mode caller obligations
- [x] `connectors/fakes/fake_higgsfield.py` + FAKES registration + observed-key-set grounding test (`tests/test_fakes.py`, 161)
- [x] `tests/test_compliance_filter.py` (85), `tests/test_qa_gates_vision.py` (19), `tests/test_qa_gates_safety.py` (26), `tests/test_qa_gates_phash.py` (16), `tests/test_qa_gates_spec.py` (15) — one per gate, each with a deliberately-failing artifact
- [x] `tests/test_generation_copy.py` (35), `tests/test_brand_kit.py` (31), `tests/test_compositing.py` (31), `tests/test_attribution.py` (31)
- [x] `tests/test_ffmpeg_install.py` (16), `tests/test_assembly.py` (27), `tests/test_audio_rights.py` (12)
- [x] `tests/test_generation_stage.py` (27), `tests/test_submit_variant.py` (25)
- [x] Dependency install behind the 03-01 package-legitimacy checkpoint: Pillow 12.3.0, imagehash 4.3.2, c2pa-python 0.37.8, faster-whisper 1.2.1; ffmpeg/ffprobe automated acquisition in 03-05

Two files were built beyond the Wave 0 list and are load-bearing rather than incidental:
`tests/test_pipeline_video_lane.py` (18) proves the video lane is WIRED rather than merely
available, and `tests/test_pipeline_caption_seam.py` (8) proves the caption reaches the gates.
Both were named as blockers at the 2026-09-03 plan check.

---

## Measured Results

Three-chunk non-slow suite, run against the real test Supabase project.

| Run | a–f | g–q | r–z | Total |
|-----|-----|-----|-----|-------|
| `/gsd:verify-work 3`, 2026-09-05 (commit `bd39d17`) | 696 passed (3m11s) | 613 passed, 1 failed (7m27s) | 765 passed (8m06s) | **2,041 passed, 0 failed** — the one failure was the verifier's own temp file caught by the D-05 AST tripwire, then removed |
| `/gsd:verify-work 4`, 2026-09-05 | 696 passed (3m25s) | 614 passed (7m44s) | 731 passed (7m57s) | **2,041 passed, 0 failed** |

Live-model gate tests, run separately: **6 passed** (~5 min), covering `test_qa_gates_vision.py`
and `test_qa_gates_safety.py`'s `slow` cases. These are the only Phase 3 tests that have ever
put a real model in front of a generated artifact, and they are image-only — see Manual-Only.

**A run-hygiene note for whoever repeats this.** Two things will mislead you and neither is a
phase defect. (1) `tests/test_creative_center.py::test_live_creative_center_end_to_end` is
`slow` and **rewrites the committed fixtures** under `tests/fixtures/research/creative_center/`
as a side effect; if you run it, the deterministic unit assertions pinned to those envelopes
(e.g. `series_length == 62`) can go red against a curve that grew a point. Revert the fixtures
or update the assertions deliberately — do not accept the drift silently. (2) `--basetemp`
must point at a directory whose PARENT exists; pytest creates the leaf only, and a missing
parent surfaces as hundreds of `FileNotFoundError [WinError 3]` errors in unrelated tests.

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions | Status |
|----------|-------------|------------|-------------------|--------|
| Package legitimacy sign-off (Pillow, imagehash, c2pa-python, faster-whisper) | supply chain (T-03-SC) | A human eye on each registry page is the control | 03-01 Task 1's blocking checkpoint | ✅ done — operator approved; all four pinned in requirements.txt |
| Telegram approval of the two live posts | criterion 1 (publish path is human-in-the-loop by design) | The approval tap is the production control, not automatable away | Operator approves the image post and the video post when paged; refusal is also a valid outcome and must leave no publications row | ⬜ blocked on 03-06/T3 |
| Composited brand rendering on-device | REQ-025 quality half | Font/logo fidelity judgment on a real phone screen | End-of-phase human-check in 03-06: view both published posts, confirm text/logo render correctly | ⬜ blocked on 03-06/T3 |
| Delivery of the real brand kit | REQ-025 | Operator-owned licensed assets; `BrandKitIncomplete` exists specifically to refuse a substitute | Deliver `config/assets/brand/ginrummysuper/` and re-run `tests/test_brand_kit.py` against the real kit | ⬜ open — the directory does not exist (measured 2026-09-05) |
| Governance ratification: credit→USD rate and per-asset cap | REQ-009 (definition of "spend") | Operator decision surfaced by RESEARCH OQ1/OQ2 — reversible defaults shipped, not settled | Review 03-06's decision block; ratify or amend `higgsfield_credit_usd_rate: 0.033` and the per-asset cap stance | ⬜ open |
| Set `higgsfield_credit_reserve_floor` | REQ-009 / REQ-008 | A governance number in a file agents cannot write | Set it, then confirm a generation stage launch stops refusing with `CreditFloorNotConfigured` | ⬜ open — `null`, and refusing today against a balance of 999,999 |
| Platform AI-label surfacing from self-signed C2PA | REQ-002 defence-in-depth (probe §5, keep `[M]`) | Requires observing the real platform's rendered post label | Inspect the live posts for platform AI labels; record the observation either way — a self-signed manifest reading "Valid" is NOT platform recognition | ⬜ blocked on 03-06/T3; `platform_recognised_disclosure` stays `None` by construction |
| **The video lane's judgment gates against a real model** | REQ-018 (criterion 2), asymmetry flagged at plan check 2026-09-03 | 03-05's video-wiring test passes the five gates with a **stub classifier**, so the safety/aesthetic rubric is structurally wired and unit-tested but never exercised against live Haiku on actual video frames. 03-03's live hazard proofs (grandchild-depicting, luck iconography) are **image-only**. ROADMAP criterion 2 does not demand a video-specific live hazard proof, so this is not an execution blocker — but the image lane's gates are empirically proven and the video lane's are not, and that asymmetry should be seen rather than discovered | At `/gsd:verify-work 3`: confirm the live video post's frames actually passed a real gate call, not a stub. If the two hazards were never posed to the model in video form, record that plainly as a known coverage gap rather than reading criterion 2 as uniformly proven | ⚠️ **CONFIRMED AS A GAP.** The six live gate tests are image-only. REQ-018 stays **Partial**, and `VIDEO_STILL_TS = 1.0` means four of five gates judge one frame of a 15–30s cut |
| Decide whether the four non-spec gates sample more than one frame of a video cut | REQ-018 | `VIDEO_STILL_TS = 1.0` is a cost decision — sampling multiplies model calls by the sample count | Either multi-frame sampling, or an accepted written limit | ⬜ open — three executors in a row declined to close it |

---

## Validation Sign-Off

- [x] All tasks have `<automated>` verify or Wave 0 dependencies
- [x] Sampling continuity: no 3 consecutive tasks without automated verify
- [x] Wave 0 covers all MISSING references — every named file exists and is collected
- [x] No watch-mode flags
- [x] Feedback latency < 60s for the **targeted** command (the full-suite figure is corrected
      above to the measured 14–19 min rather than left as an unmet 60s target)
- [x] `nyquist_compliant: true` set in frontmatter

**Approval:** the automated map is bound to executed artifacts and green. **This is not a
phase pass.** 03-06/T3 has never run, ROADMAP criterion 1 is failed and criterion 5 partial,
and REQ-018 and REQ-002 remain Partial. `03-VERIFICATION.md`'s recommendation — a Phase 3.1
carrying 03-06 Tasks 2b and 3 on the D-48 precedent — is a roadmap decision still open to the
operator.
