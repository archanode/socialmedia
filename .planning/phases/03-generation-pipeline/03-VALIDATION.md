---
phase: 3
slug: generation-pipeline
# status lifecycle: draft (seeded by plan-phase) → validated (set by validate-phase §6)
status: draft
nyquist_compliant: false
wave_0_complete: false
created: 2026-09-03
---

# Phase 3 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.
> Seeded by `/gsd:plan-phase 3` from `03-RESEARCH.md` § Validation Architecture,
> amended by the 2026-09-03 plan-check revision (finally-block credential watch,
> wired video lane, fake-grounding key-set test) and `03-TOOLING-PROBE.md`.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest with `asyncio_mode = "auto"`, `slow` marker for live-CLI / live-Haiku / network tests |
| **Config file** | `pyproject.toml` `[tool.pytest.ini_options]` (VERIFIED) |
| **Quick run command** | `.venv/Scripts/python.exe -m pytest tests/test_<file>.py -x -q` |
| **Full suite command** | `.venv/Scripts/python.exe -m pytest tests/ -q -m "slow or not slow"` |
| **Baseline collected** | 887 tests passing at phase start (HANDOFF 2026-08-31; re-collect at Wave 1 start) |
| **Estimated runtime** | quick ~2–5s · non-slow suite ~2–3min · slow adds live CLI/Haiku calls (~0.5 credits + cents per full run) |

---

## Sampling Rate

- **After every task commit:** targeted quick command for the file(s) touched, then `-m "not slow"` suite
- **After every plan wave:** full suite including `slow` (live CLI cost dry-runs are free; generation-bearing slow tests are cheapest-model only)
- **Before `/gsd:verify-work`:** full suite green including slow
- **Max feedback latency:** 60 seconds for non-slow
- **Continuity rule:** no 3 consecutive tasks without an `<automated>` verify

---

## Per-Task Verification Map

Task IDs are bound by `/gsd:validate-phase` once execution artifacts exist. Every row maps to at
least one plan task's `<automated>` verify.

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| TBD | 03-01 | 1 | REQ-025 | T-03-03 | `build_generation_brief` refuses every text-render marker; AST tripwire proves it is the only prompt construction site | unit + static | `pytest tests/test_generation_brief.py tests/test_no_text_render_bypass.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-04 | 3 | REQ-025 | T-03-03 | No CopySet/caption/headline/cta value is ever passed as `scene_prompt` (data-flow closure of the marker-list gap) | static | `pytest tests/test_no_text_render_bypass.py -x -q` (extended) | ⚠️ extend | ⬜ pending |
| TBD | 03-01 | 1 | REQ-009 | T-03-04 | Every generation submit writes `cost_ledger` BEFORE the platform call; over-cap ledger refuses before any subprocess | unit | `pytest tests/test_generation_cost_ledger.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-01 | 1 | REQ-002 (C2PA) | T-03-05 | Composite-then-sign reads back Valid; sign-then-Pillow-re-encode yields ManifestNotFound (probe §4 mechanism — cannot pass vacuously) | unit | `pytest tests/test_c2pa_embed.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-05 | 3 | REQ-002 (C2PA, encoding half) | T-03-05 | Signed assembled mp4 verifies; signing before an ffmpeg re-encode yields ManifestNotFound | unit | `pytest tests/test_assembly.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-01 | 1 | credential lifecycle | T-03-01/T-03-06 | After-snapshot comparison runs in `finally` — detection fires even when hf.exe raises; torn file pages | unit | `pytest tests/test_generation_tracer.py -x -q -m "not slow"` | ❌ W0 | ⬜ pending |
| TBD | 03-02 | 2 | credential lifecycle | T-03-06/T-03-07 | Full crash battery: raising fn + rotated file logs the event; raising fn + torn file surfaces chained error; leak-scan finds no raw token anywhere | unit | `pytest tests/test_higgsfield_credential_watch.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-02 | 2 | fake grounding (D-10) | T-03-08 | Fake's emitted key set ⊆ live-observed fixture keys (enumerated PLACEHOLDER excepted) — invented fields fail the test | structural | `pytest tests/test_fakes.py tests/test_higgsfield_cli.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-03 | 2 | REQ-018 (gates 1+2) | — | Garbled-text artifact fails vision QA; sub-threshold render fails aesthetic; two distinguishable verdicts from one call | unit + slow live | `pytest tests/test_qa_gates_vision.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-03 | 2 | REQ-018 (gate 3) | T-03-09 | Minor-depicting generated image hard-fails (no override); luck-iconography image with clean copy fails as gambling positioning | slow live | `pytest tests/test_qa_gates_safety.py -x -q -m slow` | ❌ W0 | ⬜ pending |
| TBD | 03-03 | 2 | REQ-018 (gate 4) | — | Near-duplicate (incl. re-encoded) caught against the rolling per-asset window; other-asset duplicate passes | unit | `pytest tests/test_qa_gates_phash.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-05 | 3 | REQ-018 (gate 5) | — | 1280x720 and non-H.264 artifacts rejected with named violations against the hard-coded spec table | unit | `pytest tests/test_qa_gates_spec.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-03 | 2 | compliance filter | T-03-10/T-03-11 | Word-boundary matching (bet≠better, stake≠mistake); yaml-driven parametric DENY; REVIEW tier for convert/redeem/exchange; FB caption disclosure required | unit | `pytest tests/test_compliance_filter.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-04 | 3 | REQ-002 (D-49) | T-03-14 | Facebook caption disclosure structurally injected; DENY/REVIEW copy dead-ends, never returned usable | unit | `pytest tests/test_generation_copy.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-04 | 3 | D-51 attribution | T-03-15 | Per-post link deterministic, UUID exactly once; unset base link raises typed, never a broken link | unit | `pytest tests/test_attribution.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-05 | 3 | REQ-026 | T-03-19 | Audio is generation_jobs-traced or explicit SILENT — no third path; static scan finds no platform-native audio id anywhere | unit + static | `pytest tests/test_audio_rights.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-05 | 3 | criterion 5 wiring | — | kind=video branch of generate_variant: submit/poll per clip → assemble (hook-first, 15–30s, captions, cover) → C2PA → gates → upload, asserted by seam call order | integration | `pytest tests/test_assembly.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-06 | 4 | REQ-014 shape | T-03-23 | Crash after submit resumes from `generation_jobs` on the next tick; fake submit count stays 1 | integration | `pytest tests/test_generation_stage.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-06 | 4 | REQ-018 enforcement / D-50 | T-03-21 | `submit_variant` refuses unselected, gate-incomplete, safety-failed, or non-generated-lineage variants | unit | `pytest tests/test_submit_variant.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | 03-06 | 4 | criteria 1+3+5 live | T-03-24 | Image AND assembled video posts publish live; `verify_manifest` passes on RE-DOWNLOADED storage bytes of both | slow live | `pytest tests/test_generation_stage.py -x -q -m slow` | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `tests/test_generation_brief.py`, `tests/test_no_text_render_bypass.py` — REQ-025 gate + AST tripwire (03-01), extended with the CopySet data-flow assertion (03-04)
- [ ] `tests/test_generation_cost_ledger.py` — REQ-009 generation call sites (the REQUIREMENTS "REQ-009 status detail" carry-in: this phase MUST prove its own ledger writes)
- [ ] `tests/test_c2pa_embed.py` — probe-recipe chain signing, composite-then-sign / sign-then-composite pair
- [ ] `tests/test_generation_tracer.py` — tracer e2e (live, slow) + non-slow unit paths
- [ ] `tests/test_higgsfield_credential_watch.py` + `tests/test_higgsfield_cli.py` — finally-semantics battery, fail-mode caller obligations
- [ ] `connectors/fakes/fake_higgsfield.py` + FAKES registration + observed-key-set grounding test
- [ ] `tests/test_compliance_filter.py`, `tests/test_qa_gates_vision.py`, `tests/test_qa_gates_safety.py`, `tests/test_qa_gates_phash.py`, `tests/test_qa_gates_spec.py` — one per gate, each with a deliberately-failing artifact
- [ ] `tests/test_generation_copy.py`, `tests/test_brand_kit.py`, `tests/test_compositing.py`, `tests/test_attribution.py`
- [ ] `tests/test_ffmpeg_install.py`, `tests/test_assembly.py`, `tests/test_audio_rights.py`
- [ ] `tests/test_generation_stage.py`, `tests/test_submit_variant.py`
- [ ] Dependency install behind the 03-01 package-legitimacy checkpoint: Pillow 12.3.0, imagehash 4.3.2, c2pa-python 0.37.8 (faster-whisper 1.2.1 deferred to 03-05); ffmpeg/ffprobe automated acquisition in 03-05

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Telegram approval of the two live posts | criterion 1 (publish path is human-in-the-loop by design) | The approval tap is the production control, not automatable away | Operator approves the image post and the video post when paged; refusal is also a valid outcome and must leave no publications row |
| Composited brand rendering on-device | REQ-025 quality half | Font/logo fidelity judgment on a real phone screen | End-of-phase human-check in 03-06: view both published posts, confirm text/logo render correctly |
| Governance ratification: credit→USD rate and per-asset cap | REQ-009 (definition of "spend") | Operator decision surfaced by RESEARCH OQ1/OQ2 — reversible defaults shipped, not settled | Review 03-06 SUMMARY's decision block; ratify or amend `higgsfield_credit_usd_rate` and the per-asset cap stance |
| Platform AI-label surfacing from self-signed C2PA | REQ-002 defence-in-depth (probe §5, keep `[M]`) | Requires observing the real platform's rendered post label | Inspect the live posts for platform AI labels; record the observation either way — a self-signed manifest reading "Valid" is NOT platform recognition |
| **The video lane's judgment gates against a real model** | REQ-018 (criterion 2), asymmetry flagged at plan check 2026-09-03 | 03-05's video-wiring test passes the five gates with a **stub classifier**, so the safety/aesthetic rubric is structurally wired and unit-tested but never exercised against live Haiku on actual video frames. 03-03's live hazard proofs (grandchild-depicting, luck iconography) are **image-only**. ROADMAP criterion 2 does not demand a video-specific live hazard proof, so this is not an execution blocker — but the image lane's gates are empirically proven and the video lane's are not, and that asymmetry should be seen rather than discovered | At `/gsd:verify-work 3`: confirm the live video post's frames actually passed a real gate call, not a stub. If the two hazards were never posed to the model in video form, record that plainly as a known coverage gap rather than reading criterion 2 as uniformly proven |

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 60s (non-slow)
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
