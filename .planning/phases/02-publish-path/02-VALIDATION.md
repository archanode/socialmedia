---
phase: 2
slug: publish-path
# status lifecycle: draft (seeded by plan-phase) → validated (set by validate-phase §6)
status: draft
nyquist_compliant: false
wave_0_complete: false
created: 2026-08-27
---

# Phase 2 — Validation Strategy

> Per-phase validation contract for feedback sampling during execution.
> Seeded by `/gsd:plan-phase 2` from `02-RESEARCH.md` § Validation Architecture.

---

## Test Infrastructure

| Property | Value |
|----------|-------|
| **Framework** | pytest with `pytest-asyncio` (`asyncio_mode = "auto"`) |
| **Config file** | `pyproject.toml` `[tool.pytest.ini_options]` (VERIFIED) |
| **Quick run command** | `.venv/Scripts/python.exe -m pytest tests/test_<file>.py -x -q` |
| **Full suite command** | `.venv/Scripts/python.exe -m pytest -q` |
| **Baseline collected** | 512 tests at phase start (VERIFIED via `pytest --collect-only -q`) |
| **Estimated runtime** | quick ~2–5s · full suite ~60s |

---

## Sampling Rate

- **After every task commit:** run the targeted quick command for the file(s) touched
- **After every plan wave:** `.venv/Scripts/python.exe -m pytest -q`
- **Before `/gsd:verify-work`:** full suite must be green
- **Max feedback latency:** 60 seconds
- **Continuity rule:** no 3 consecutive tasks without an `<automated>` verify

---

## Per-Task Verification Map

Task IDs are bound by `/gsd:validate-phase` once plans exist. This table is the
requirement→test contract the planner must satisfy; every row must map to at least
one task's `<automated>` verify.

| Task ID | Plan | Wave | Requirement | Threat Ref | Secure Behavior | Test Type | Automated Command | File Exists | Status |
|---------|------|------|-------------|------------|-----------------|-----------|-------------------|-------------|--------|
| TBD | TBD | TBD | REQ-001 | T-02-dbl | Crash between platform call and record replays to exactly one platform post per channel | integration | `pytest tests/test_publish_idempotency.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | TBD | TBD | REQ-001 | T-02-dbl | `publications.idempotency_key` UNIQUE rejects a second insert for the same (content_item_id, channel_id) | unit | `pytest tests/test_publish_idempotency.py::test_duplicate_idempotency_key_raises -x` | ❌ W0 | ⬜ pending |
| TBD | TBD | TBD | REQ-002 | T-02-disc | Every outbound payload carries the platform disclosure flag true (`isAiGenerated` / `video_made_with_ai`) | unit | `pytest tests/test_disclosure_guard.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | TBD | TBD | REQ-002 | T-02-disc | Publish is rejected when the disclosure flag is absent or false | unit | `pytest tests/test_disclosure_guard.py::test_rejects_missing_disclosure -x` | ❌ W0 | ⬜ pending |
| TBD | TBD | TBD | REQ-002 (FB) | T-02-disc | Facebook disclosure path behaves per the resolution of Open Question 2 | unit | `pytest tests/test_disclosure_guard.py::test_facebook_disclosure_path -x` | ❌ W0 | ⬜ pending |
| TBD | TBD | TBD | REQ-003 | T-02-eng | No platform client module exposes a like/follow/outbound-comment method | static | `pytest tests/test_permission_discipline.py -x -q` (extended to `connectors/zernio_client.py`) | ⚠️ extend | ⬜ pending |
| TBD | TBD | TBD | REQ-015 | T-02-tok | Live TikTok refresh-token rotation exercised twice; persisted token matches last issued | manual/live | `python -m connectors.tiktok_oauth rotate` ×2 per `CHECKLIST-human-steps.md` + automated persisted-token assertion | ❌ W0 | ⬜ pending |
| TBD | TBD | TBD | REQ-015 | T-02-tok | Crash injected between refresh and persist leaves a detected, escalating state | integration | `pytest tests/test_tiktok_oauth.py -x -q` | ⚠️ mock exists | ⬜ pending |
| TBD | TBD | TBD | REQ-016 | — | Scheduled collector writes `metrics_timeseries` rows for every live publication on cadence | integration | `pytest tests/test_metrics_collector.py -x -q` | ❌ W0 | ⬜ pending |
| TBD | TBD | TBD | REQ-016 | — | A collection gap surfaces as a tiered alert (D-43), never silently | unit | `pytest tests/test_metrics_collector.py::test_gap_detection_tiers -x` | ❌ W0 | ⬜ pending |
| TBD | TBD | TBD | REQ-029 | T-02-link | Facebook publisher rejects a link-post payload | unit | `pytest tests/test_facebook_payload.py::test_rejects_link_post -x` | ❌ W0 | ⬜ pending |
| TBD | TBD | TBD | REQ-032 | T-02-vis | TikTok publisher refuses non-`SELF_ONLY` visibility while the D-32 probe-passed flag is unset | unit | `pytest tests/test_visibility_probe.py -x -q` | ❌ W0 | ⬜ pending |

*Status: ⬜ pending · ✅ green · ❌ red · ⚠️ flaky*

---

## Wave 0 Requirements

- [ ] `tests/test_publish_idempotency.py` — stubs for REQ-001
- [ ] `tests/test_disclosure_guard.py` — stubs for REQ-002 (all three platforms)
- [ ] `tests/test_fake_zernio.py` — contract-grounded fake matching `FakeAdapterBase` discipline (D-08/D-09)
- [ ] `tests/test_metrics_collector.py` — stubs for REQ-016, D-42/43/44
- [ ] `tests/test_facebook_payload.py` — stubs for REQ-029
- [ ] `tests/test_visibility_probe.py` — stubs for D-32 / REQ-032
- [ ] `tests/test_tiktok_oauth.py` — production port of the SPIKE-002 mock-based rotation pattern
- [ ] Extend `tests/test_permission_discipline.py` static tripwire to cover the new Zernio client module (REQ-003)
- Framework install: **none** — pytest is already present and configured.

---

## Manual-Only Verifications

| Behavior | Requirement | Why Manual | Test Instructions |
|----------|-------------|------------|-------------------|
| Live TikTok OAuth consent + two real refresh rotations | REQ-015 | Requires a browser consent screen and an operator-registered TikTok developer app; cannot be automated | `.planning/spikes/002-tiktok-round-trip/CHECKLIST-human-steps.md` steps 1–4, against the production module |
| First live publish to each of the three real channels | Success Criterion 1 | Writes to real third-party platforms; irreversible and account-bound | Publish one hand-written item per channel, confirm the post exists on-platform, record the platform post id |
| D-32 visibility probe (silent-private detection) | REQ-032 | Requires observing the real platform's rendered post, not an API echo | Publish `SELF_ONLY`, confirm on-device the post is genuinely private before clearing the probe-passed flag |

---

## Validation Sign-Off

- [ ] All tasks have `<automated>` verify or Wave 0 dependencies
- [ ] Sampling continuity: no 3 consecutive tasks without automated verify
- [ ] Wave 0 covers all MISSING references
- [ ] No watch-mode flags
- [ ] Feedback latency < 60s
- [ ] `nyquist_compliant: true` set in frontmatter

**Approval:** pending
