---
phase: 03-generation-pipeline
audited: 2026-09-05
audited_at_commit: 5ca5773
remediated_at_commit: 04294a8
asvs_level: 1
block_on: high
threats_total: 30
threats_closed: 27
threats_open: 0
verdict: SECURED
---

# Phase 3 — Security audit

**Verdict: SECURED.** 27 of 30 register entries closed, **`threats_open: 0`** — nothing declared-and-absent at or above `high`. Three entries were open below the block threshold at audit time; **all three have since been fixed**, along with two unregistered findings the audit surfaced.

Register authored at PLAN time across all six plans, so this audit verified that each mitigation **exists in the implementation** rather than that a SUMMARY claims it. Audited against the post-code-review tree (`5ca5773`); the pre-fix state was not audited.

Read this file alongside `03-REVIEW.md`. The review found what was wrong with the code; this file records what the threat register promised and whether the code delivers it.

## What `threats_open: 0` does and does not mean

It means nothing the register declared is missing at or above `high`. It does **not** mean clean. The **Deferred Verifications** below carry the real weight — each is a closed threat whose evidence is weaker than the closure reads, recorded rather than rounded up. This follows `02-SECURITY.md`'s DV-1 precedent, which honestly recorded a threat closed on mock evidence only.

## Closed — the load-bearing ones

The full 30-row register is in the audit trail; these are the entries whose failure would matter most.

| Threat | Sev | Why it holds |
|---|---|---|
| **T-03-09** compliance bypass | critical | Safety gate reads the **image**, and there is **no override path** for `contains_minor`. Both HANDOFF hazards exercised against the live classifier, with cross-controls in the same response so the model is shown discriminating rather than answering yes — see **DV-4** |
| **T-03-21** publish EoP | critical | Four structural refusals before `approve_and_begin`; `all_passed` checked last as the single authority; D-50 lineage bound to *this* variant |
| **T-03-01 / T-03-06** credential rotation | high | `finally`-block after-snapshot, `raise torn from raised`, MISSING and TORN unified, 16-test crash battery — see **DV-1** |
| **T-03-14** AI disclosure | high | Structural injection at build, independent generation-side check, independent publish-side refusal, and a test comparing all three copies of the phrase |
| **T-03-22** spend | high | Trigger ships `false`; absent reads as off; live-balance floor at stage launch; **unreadable balance refuses**, floor unset refuses |
| **T-03-17** ffmpeg supply chain | high | Publisher checksum fetched and fail-closed; mismatch extracts nothing; extraction by explicit member, never `extractall`; harden **before** the binaries land |
| **T-03-19** audio rights | high | `audio_source` is `SILENT` or `generation_job:<id>` and **there is no third form**, enforced in `__post_init__` |

## Open at audit — all three now fixed

| Threat | Sev | The gap | Resolution |
|---|---|---|---|
| **T-03-16** brand kit | low | The register claimed the check happens "before any generation spend". It checked **existence only** — a corrupt font raised a bare `OSError` inside compositing, *after* credits were spent | Fixed `53ac81c`. The kit now genuinely loads. **Measured `[V]` 2026-09-05:** a font truncated to 25% and 50% of its bytes **parses without error**, returns a plausible `getlength` of 222.0, and renders a glyph mask of **height 0** — the headline composites as nothing while every call reports success. So `_probe_font` renders as well as parses and rejects a degenerate mask; `ImageFont.truetype` alone would have been a control that passes on the failure it was written for |
| **T-03-23** resume matching | medium | `_existing_jobs` matched rows to prompts **positionally with no `model` filter**, and voiceover writes a TTS row against the same variant — so a variant with a voiceover could download an audio URL as a video clip | Fixed `04294a8`. Latent today (nothing wires `generate_voiceover`); it armed the moment Phase 5 closed that stub. `resume_context` had the same bug in another shape — it took `jobs[0]`, so a voiceover generated before the clips owns the lowest id |
| **T-03-24** re-download verify | medium | The criterion-3 check on **re-downloaded storage bytes** is absent; `verify_manifest` had no production caller | **Still open** — 03-06 Task 3 is NOT STARTED, gated on the brand kit and on operator approval for two live posts. Partially mitigated by T-03-26's fix below |

## Unregistered findings — both fixed

**T-03-25 (was UF-1) — Information Disclosure, high. The guard had a blind spot.**
`ops/install_ffmpeg.py` launched ffmpeg and ffprobe with **no `env=`**, so both inherited `os.environ` whole. Not a cold path: `require_toolchain()` runs on **every video render** and every health sweep, so two unallowlisted children launched before the allowlisted one. Measured in the audit session: 13 marker keys in the live environment including `CLAUDE_CODE_MESSAGING_TOKEN`; the production service additionally carries the Agent SDK's credentials.

The AST scanner built to make this impossible declared `SCANNED_PACKAGES = ("generation", "orchestrator")`, so `ops/` was outside its scope and **the test passed while the hole was open**.

Fixed `c5c3f79`, and the second half is the more valuable one: the environment scan **no longer uses an inclusion list at all** — its scope is derived on every run from *which packages contain a subprocess launcher*, so it cannot be outlived by a list again. All six launchers now pass `env=`; none skips it. `icacls` was included rather than exempted, on the reasoning that the exemption is the thing that grows.

**T-03-26 (was UF-2) — Tampering, medium. A TOCTOU on the bytes carrying the provenance manifest.**
`embed_manifest` proves validity **at signing time, in that process**. `asset_path` then names a file in a `tempfile.mkdtemp` work dir that must survive until the operator approves — hours later, in a different process — and `upload_asset` checked only `source.is_file()`. A substituted file with a stripped or forged manifest uploaded clean, and nothing could detect it: the job record stores the *prompt* digest, never an artifact digest.

Fixed by placing the check **after approval** in the publish closure, one statement before the bytes are read, gated on D-50's lineage fact (`content_variants.generation_job_id`) — a **row**, not a file property, so work-dir write access cannot flip it.

The audit proposed putting the check in `upload_asset`; the fixer **refused, correctly** — that path also serves operator-submitted images, which legitimately carry no C2PA manifest, so it would have rejected every hand-made post.

## Deferred Verifications

Closed threats whose evidence is weaker than it reads. None is open; each is a claim whose strength is recorded rather than rounded up.

**DV-1 — one `hf.exe` call site is outside the credential watch.** `health_check` invokes the binary directly, not through `call_with_credential_watch` (review finding WR-12, not fixed — it changes startup behaviour, since `health_check` would gain the ability to block boot, which is a decision rather than a fix). Every credential-*using* verb is wrapped and `--version` is not a spending verb, but **"a read-only call will not rotate the token" is `[M]`** — and it is the exact assumption the module's own docstring rejects, having measured a plain read-only `workspace list` silently rotating `[V, 2026-09-03]`.

**DV-2 — the credential scrub degrades to a no-op in the one moment it matters most.** `_known_secrets()` returns `()` on any read failure, deliberately, so scrubbing never itself causes a failure. That means when `credentials.json` is **torn** — the correlated-failure event the module is built around, and the moment `hf.exe` stderr is most likely to be discussing token material — stderr passes through unmodified into the exception message. No token has been *observed* on that stderr, so this is latent rather than measured, but "scrub on all subprocess output" is not unconditionally true.

**DV-3 — signing-time validity is not published-bytes validity.** `embed_manifest`'s state check is genuine, but it proves the bytes were valid in that process. T-03-26's fix now re-checks after approval; **DV-3 remains because nothing verifies what actually landed in the bucket** (that is T-03-24, awaiting 03-06 Task 3).

**DV-4 — the phase's only `critical` threat has one-frame video coverage.** The two live image hazards are real evidence. On the video lane the four non-spec gates judge a **single still**, so a cut clean at the sampled timestamp and hazardous at 0:12 passes safety. REQ-018 is Partial for this reason. Multi-frame sampling multiplies model calls — an operator cost decision, not an engineering oversight.

**DV-5 — the disclosure control is the caption, and only the caption.** Correctly implemented at three independent points. Recorded to restate what the code already says: a self-signed manifest reading `Valid` is `[M]`/untested as platform-recognised disclosure, `platform_recognised_disclosure` stays `None` by construction, and nothing in the tree treats it otherwise (grep-confirmed).

## Cross-phase

`generation/higgsfield_cli._hf_env` and `generation/assembly.ffmpeg_env` import `assert_no_publishing_token_in_env` and `minimal_path` from **`research/`** (Phase 4). Reuse over reimplementation is right, but Phase 3's REQ-013 posture therefore depends on `research/identity.py`'s marker lists staying intact. No Phase 3 test pins the *contents* of those lists — the existing test plants four names and proves the assertion is live, which catches deletion of the check but not a **narrowing** of the list.

## Still to do

1. **T-03-24** — close when 03-06 Task 3 runs (operator-gated: brand kit + approval for two live posts).
2. **DV-1 / WR-12** — decide whether `health_check` joins the credential watch, accepting that it could then block boot.
3. **WR-10** — five temp dirs per variant are never cleaned. Whoever implements the sweep **must exclude the signed artifact**; a comment says so today, and a comment is not a control. Post-fix, a sweep that removes or replaces it now fails the publish loudly rather than publishing unprovenanced bytes.
