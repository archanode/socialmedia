# Phase 3: Generation pipeline - Research

**Researched:** 2026-09-02/03
**Domain:** Unattended AI media generation (Higgsfield CLI), programmatic compositing, C2PA
provenance, shot assembly, five pre-publish QA gates
**Confidence:** HIGH on integration mechanics and credential lifecycle (directly measured this
session, on this machine, against the live account) / MEDIUM on QA-gate library choices and C2PA
durability (cross-checked secondary sources, one primary source unreachable) / LOW-and-excluded on
anything that would have been marketing-only

**Evidence tagging convention.** This document uses CLAUDE.md's own scheme, not a generic one,
because that is what this project's downstream consumers (planner, discuss-phase, code review)
already parse: `[V]` verified against a primary source or a tool run this session, `[E]` evidenced
by a disclosed-methodology source, `[M]` mixed/secondary consensus — recorded as a prior to test,
never a fact — and `[F]` folklore, which is excluded outright rather than written down softly. Where
a claim was confirmed by literally running a command in this session (subprocess output, file
fingerprint, PyPI/npm registry lookup), it is marked `[V, this session]` so the planner can tell
"verified against vendor docs" apart from "verified by direct measurement," which is the stronger
of the two.

## Summary

Phase 3's central technical risk is not the generation models — the credit economics are settled
(SPIKE-001, CONFIRMED) — it is **how a Python service running as LocalSystem drives a Node-installed
CLI unattended**, and the roadmap's own written scope line (`higgsfield-client`, the Cloud API SDK)
is the wrong tool for that job and must not be carried into planning. This research replaces it with
a concrete, measured integration: call the CLI's underlying compiled binary directly
(`vendor/hf.exe`, found by reading the npm shim), never the Cloud API, never Node at call time.

The single most consequential finding this session is a **direct, tool-verified answer to the
project's #1 open blocker**: does Higgsfield's refresh token rotate? Yes — both the access-token and
refresh-token fingerprints changed across a refresh event this session (detail in "Credential
Lifecycle" below), fingerprinted the same way `connectors/tiktok_oauth.py` does, never printing a
raw value. HANDOFF.md and STATE.md both told the next session to "design as if it rotates." That is
no longer a hedge — it is now `[V, this session]`, and the write-ahead marker pattern from
`connectors/tiktok_oauth.py` is not optional defensive engineering, it is a requirement with
evidence behind it.

Two further operational facts, found by reading the actual installed files rather than the docs,
change what a plan should assume: (1) the npm global bin directory is on the **user's** PATH only —
the **machine** PATH that LocalSystem's process inherits does not contain it, so a bare `"higgsfield"`
subprocess call will fail on the production service even though it works in every interactive
session; (2) the CLI needs a **workspace selected** (a *second*, separate small JSON file,
`~/.config/higgsfield/config.json`, distinct from `credentials.json`) before `generate`, `model`, or
`upload` commands will run at all — an unattended caller must ensure this itself rather than assume
a fresh environment already has it.

On the generation side: the three decided image models (`nano_banana_pro`, `seedream_v4_5`, Soul 2.0
as `text2image_soul_v2`) all exist as live job types today and their credit costs were independently
confirmed via a *second* method this session (`higgsfield generate cost`, which creates no job and
spends nothing) — they match the spike's browser-sourced pricing table exactly for images. Kling
3.0's video pricing does **not** cleanly match the pricing-page table once `sound` and `mode` are
accounted for, which becomes an actionable recommendation: use the live cost dry-run as the
authoritative pre-flight for `cost_ledger`, not a hardcoded table.

For the five QA gates, the most important finding is architectural, not a library choice: CLAUDE.md
already assigns Haiku 4.5 to "Art Director, Video Producer, and all classification/tagging/
moderation." That one decision, taken seriously, collapses three of the five gates (vision QA,
aesthetic score, safety/NSFW) into calls the stack already has — no CLIP model, no third-party
moderation vendor, no new heavyweight ML dependency. Only perceptual-hash dedup (`imagehash`) and
`ffprobe` spec validation need new tooling, and `ffmpeg`/`ffprobe` are **not installed on this
machine** — a real environment gap, not a hypothetical one.

For C2PA (REQ-002's second half), the research surfaced a genuine risk in how D-50's own note is
worded ("provenance metadata can be embedded at generation"): a plain C2PA manifest is a hash-bound
record of the exact bytes it was signed over, and does not survive a subsequent Pillow re-save or
ffmpeg re-encode. Embedding it at raw-generation time — before compositing and shot assembly — would
almost certainly produce a signature that fails validation by the time the artifact reaches Zernio,
silently defeating the criterion it exists to satisfy. The fix costs nothing extra: embed C2PA as the
**last** step in the pipeline, after every pixel-touching transformation is done.

**Primary recommendation:** build a `GenerationPort` adapter around `hf.exe` invoked by absolute
path with an explicit `USERPROFILE` override (submit via `generate create --json`, poll via
`generate get <id> --json`/`generate wait`, cost-check via `generate cost` before every submit); wrap
every CLI invocation — not just explicit "refresh" calls — in a before/after fingerprint of
`credentials.json` reusing the write-ahead pattern already proven in `connectors/tiktok_oauth.py`;
run vision QA + aesthetic scoring + safety moderation as Haiku 4.5 structured-output calls rather
than standing up new ML infrastructure; composite text with Pillow (not Satori, see Alternatives);
embed C2PA as the literal final byte-write before upload; and install `ffmpeg`/`ffprobe` via a
one-time absolute-path download rather than a pip wrapper package.

<phase_requirements>
## Phase Requirements

| ID | Description | Research Support |
|----|-------------|------------------|
| REQ-018 | Five pre-publish QA gates: vision QA, aesthetic score, safety/NSFW, phash dedup, ffprobe spec validation | See "The Five QA Gates" — library/model choice per gate, deliberately-failing artifact recipe, cost/local split |
| REQ-025 | Text/logo/CTA composited programmatically, never baked in by the image model | See "Programmatic Compositing" and "Enforcing REQ-025" — builder-refuses pattern + structural test, mirroring `connectors/payload_builders.py` |
| REQ-026 | Audio rights fully controlled | See "Audio Rights" — Higgsfield's own `voices` (TTS) as the single-vendor answer; silent/captions-only as the honest fallback |
| REQ-002 (C2PA half) | Final artifacts carry C2PA/IPTC metadata surviving compositing and encoding | See "C2PA: Embed Last, Not First" — the durability risk and the pipeline-ordering fix |
| REQ-009 (generation half) | Every generation call writes `cost_ledger`, tagged by asset and agent role | See "Cost Ledger Integration" — `generate cost` dry-run as the pre-flight, and the credits-vs-USD open question |
| REQ-012 (exploration floor, awareness only) | 15-25% of weekly posts explore low-confidence attribute combinations | Not implemented in Phase 3 (calendar/strategy is Phase 5) — noted only so Phase 3's `content_variants`/`generation_jobs` shape does not foreclose it; see "Architecture Patterns" |
</phase_requirements>

## Architectural Responsibility Map

| Capability | Primary Tier | Secondary Tier | Rationale |
|------------|-------------|----------------|-----------|
| Raw media generation (image/video) | External provider (Higgsfield, out-of-process CLI) | Pipeline stage (submits/polls) | The provider owns the model; our code owns only orchestration and crash-safety around it |
| Credential lifecycle for the provider | External CLI's own black-box refresh, observed not controlled | Pipeline stage (fingerprint-and-detect wrapper) | We cannot call "refresh" ourselves (CLI does it transparently); our layer can only detect and escalate, exactly like `connectors/tiktok_oauth.py`'s stated guarantee ("detection, not survival") |
| Cost estimation & ledger write | Pipeline stage (Python, `db/spend_guard.py` + `cost_ledger`) | External provider (`generate cost` as the data source) | REQ-009 requires our own ledger; the provider is only where the true current price comes from |
| Text/logo/CTA rendering | Pipeline stage (Pillow, in-process) | — | REQ-025 requires this NOT be the model's job at all |
| Vision QA / aesthetic / safety scoring | LLM classification tier (Claude Haiku 4.5 via Agent SDK) | — | CLAUDE.md's own model assignment already places "all classification/tagging/moderation" here; building a separate CLIP/moderation stack would duplicate a decided capability |
| Duplicate detection (phash) | Pipeline stage (Python, `imagehash`) | Database (rolling per-asset window read from `content_variants`/`publications`) | Pure local computation; the "rolling window" is a DB query, not a service |
| Spec validation (ffprobe) | Local media toolchain (ffmpeg/ffprobe binary, subprocess) | Pipeline stage (hard-coded spec table) | ffprobe reads container/codec facts no Python library reimplements reliably |
| Shot assembly / caption burn-in | Local media toolchain (ffmpeg, subprocess) | Pipeline stage (assembly plan: which clips, in what order, hook placement) | ffmpeg does the pixel work; our code decides the edit |
| C2PA embedding | Pipeline stage (`c2pa-python`, in-process, LAST step) | — | Must run after every other transform or the manifest is signed over bytes that no longer exist |
| Final artifact storage | Database/Storage (Supabase Storage, `publish/upload.py`'s existing bucket) | — | Phase 2 already built this; Phase 3 should feed it, not build a second path |
| Downstream consumption | Publish path (Phase 2, `ops/submit.py` → `publish/guard.py` → Zernio) | — | Phase 3's output is a `content_variants.asset_path` + `caption_text`; the publish path is unchanged |

## Standard Stack

### Core

| Library | Version | Purpose | Why Standard |
|---------|---------|---------|--------------|
| `@higgsfield/cli` (invoked as `vendor/hf.exe`, not via npm/node) | 1.1.24, built 2026-08-29 `[V, this session — higgsfield --version]` | Image/video generation, cost estimation, TTS voices | CLAUDE.md deviation 5: this REPLACES `higgsfield-client` from the roadmap's written scope, which targets the wrong product (Cloud API, a separate billing surface from the operator's Studio/Ultra subscription) |
| Claude Agent SDK (`claude-agent-sdk==0.2.144`, already pinned) | 0.2.144 — already in `requirements.txt`, no change needed | Vision QA, aesthetic scoring, safety moderation via Haiku 4.5 | Already the decided stack (CLAUDE.md: "Haiku 4.5 for ... all classification/tagging/moderation"); adding a separate ML stack for this would contradict a locked decision |
| Pillow | 12.3.0 `[V, this session — pip index versions]` | Text/logo/CTA compositing (REQ-025) | Already named in MEDIA_SYSTEM_BRIEF.md §A4; pure Python, no second language runtime, mature |
| `imagehash` | 4.3.2 `[V, this session — pip index versions]` | Perceptual-hash duplicate detection (REQ-018 gate 4) | Named in the brief `[E]`; the de facto standard pHash/dHash library, built on PIL + numpy/scipy, both cheap dependencies |
| `c2pa-python` | 0.37.8 `[V, this session — pip index versions; NOTE: much newer than the 0.2.1 a plain web search would surface — always re-check the registry]` | C2PA manifest signing (REQ-002) | Official Content Authenticity Initiative binding; the only non-vendor-lock-in path to a real C2PA manifest |
| `faster-whisper` | 1.2.1 `[V, this session — pip index versions]` | Transcription for caption timing, when audio wording is not already known from a TTS script | CTranslate2-based; `[E]` 2-4x faster than `openai-whisper` on CPU with equal accuracy — this machine has no confirmed GPU, so CPU throughput is the relevant axis |
| ffmpeg + ffprobe (binaries, NOT a pip wrapper) | Not installed on this machine — see Environment Availability | Video overlays, audio mixing, caption burn-in, shot concatenation, spec-validation gate | Named in the brief; industry standard; no Python reimplementation is credible for REQ-018 gate 5 |

### Supporting

| Library | Version | Purpose | When to Use |
|---------|---------|---------|-------------|
| `httpx` (already pinned, 0.28.1) | 0.28.1 | Safety-moderation defense-in-depth call (optional, see below) | If the operator wants a second, cheap, purpose-built moderation check stacked behind Haiku's judgment for the 18+/no-minors hard rule — no new dependency, same pattern `connectors/tiktok_oauth.py` already uses for raw HTTP |
| `imageio-ffmpeg` | 0.6.0 `[V, this session — pip index versions]` | Dev-machine convenience: bundles an `ffmpeg` (NOT `ffprobe`) binary in the wheel, no admin rights needed `[E]` | Local/dev testing only — see Environment Availability for why it is not sufficient alone for production |

### Alternatives Considered

| Instead of | Could Use | Tradeoff |
|------------|-----------|----------|
| Pillow for compositing | Satori + resvg (brief's other suggestion) | Satori is a Node/JS library (Vercel's `@vercel/og` engine); adopting it means a SECOND cross-language subprocess boundary (Higgsfield's CLI is already one) for marginal gain on a fixed-template use case. Recommend Pillow now; revisit Satori only if template complexity genuinely outgrows simple layered overlays (matches the brief's own phrasing: "if animated caption styling justifies the setup") |
| Haiku 4.5 for safety/NSFW moderation | A dedicated third-party moderation API (OpenAI's `omni-moderation-latest`, free for API users `[E]`; Google Vision SafeSearch $1.50/1k `[E]`; AWS Rekognition $1.00/1k `[E]`) | CLAUDE.md's model assignment already puts moderation on Haiku 4.5, so a third-party vendor is not the default — but given this asset carries an explicit hard 18+/no-minors rule (age_rating consequence block in `config/assets/ginrummysuper.yaml`), a free, purpose-built moderation call as a SECOND independent check costs nothing and is worth the planner's consideration as defense-in-depth, not as a replacement |
| `c2pa-python` hard-binding manifest alone | Durable Content Credentials (invisible watermarking, e.g. Google SynthID / Adobe+Digimarc) `[E]` | Watermark-based durability requires a vendor partnership/licensed technology this project does not have; out of reach for Phase 3. The practical fix is pipeline ordering (embed last), not watermarking |
| Direct `hf.exe` subprocess invocation | The `higgsfield` MCP server (`https://mcp.higgsfield.ai/mcp`) over HTTP | MCP is designed for an interactive agent session (Claude Code, ChatGPT, etc.), not a headless APScheduler-triggered Python stage; there is no documented unattended MCP client pattern, and it adds a network+auth surface (its own token?) on top of the CLI's. The CLI's `--json` flag already gives every generation/cost/model-listing capability MCP would, with a much smaller integration surface (one subprocess call vs. an HTTP+session protocol) |

**Installation:**
```bash
# Python side — add to requirements.txt (pinned per this session's registry check)
pip install Pillow==12.3.0 imagehash==4.3.2 c2pa-python==0.37.8 faster-whisper==1.2.1

# ffmpeg/ffprobe: see Environment Availability — NOT a pip package for production.

# Higgsfield CLI is ALREADY installed and proven on this machine (npm i -g @higgsfield/cli,
# version 1.1.24). Do not reinstall via npm for the production service account; instead
# reference the already-materialized binary directly (see Common Pitfalls).
```

**Version verification:** All versions above were confirmed this session via
`pip index versions <package>` against the live PyPI index and `higgsfield --version` /
`npm view @higgsfield/cli version` against the live registries — not recalled from training data.
`c2pa-python` in particular: a plain web search surfaces `0.2.1` as "the" version because that is
what appears in search-indexed pages; the registry's actual latest is `0.37.8`, seventy-some releases
later. This is exactly the kind of staleness CLAUDE.md's evidence discipline exists to catch — pin
`0.37.8`, not what a search engine's cache shows.

## Package Legitimacy Audit

Ecosystem: PyPI (six packages) + npm (one, already installed). Checked via the project's
package-legitimacy seam this session.

| Package | Registry | Age (latest release) | Downloads | Source Repo | Verdict | Disposition |
|---------|----------|----------------------|-----------|--------------|---------|-------------|
| `Pillow` | PyPI | 2026-07-01 | unknown (tool could not reach downloads data) | github.com/python-pillow/Pillow | SUS | Flagged by tooling only — see note below. Approved for use |
| `imagehash` | PyPI | 2025-02-01 | unknown | github.com/JohannesBuchner/imagehash | SUS | Flagged by tooling only. Approved for use |
| `faster-whisper` | PyPI | 2025-10-31 | unknown | github.com/SYSTRAN/faster-whisper | SUS | Flagged by tooling only. Approved for use |
| `imageio-ffmpeg` | PyPI | 2025-01-16 | unknown | github.com/imageio/imageio-ffmpeg | SUS | Flagged by tooling only. Approved for dev-only use |
| `opencv-python-headless` | PyPI | 2026-07-02 | unknown | github.com/opencv/opencv-python | SUS | Flagged by tooling only. **Not actually recommended** — no gate in this phase needs OpenCV once Haiku 4.5 handles vision QA/aesthetic; listed only because it was screened, not because it is proposed |
| `c2pa-python` | PyPI | 2026-08-27 (latest of 70+ releases back to 2023-era 0.1.0 `[V, this session — pip index versions]`) | unknown | **none in registry metadata** — but `[V, this session]` the real repo is `github.com/contentauth/c2pa-python`, the official Content Authenticity Initiative org | SUS | Flagged — "too-new" fired on the LATEST version's publish date, not the project's age (70 releases of history contradicts "new"). Planner should add `checkpoint:human-verify` before first use anyway, given this package writes the artifact REQ-002 depends on |
| `@higgsfield/cli` | npm | published under `higgsfield-ai` org; already installed, version 1.1.24 | not queried (already proven working) | `git+https://github.com/higgsfield-ai/cli.git` `[V, this session — npm view]` | OK (not run through the automated gate — already installed and functionally proven this session across a dozen live commands) | Approved — see note on `install.js` below |

**Packages removed due to `[SLOP]` verdict:** none.
**Packages flagged as suspicious `[SUS]`:** `Pillow`, `imagehash`, `faster-whisper`, `imageio-ffmpeg`,
`opencv-python-headless` (not recommended for use), `c2pa-python`.

**Why five well-known packages all show SUS.** Every single package checked this session — including
`Pillow`, one of the most widely used libraries in the Python ecosystem — came back with
`weeklyDownloads: null` and the reason `unknown-downloads`. That is the automated tool's
downloads-data source being unreachable in this environment, not six independently suspicious
findings. Recorded honestly per protocol (SUS stays SUS, a `checkpoint:human-verify` is still the
planner's job) rather than silently upgraded to OK on my own authority, but the planner should read
this note before treating the flag as a real signal for `Pillow`/`imagehash`/`faster-whisper`/
`imageio-ffmpeg` specifically. `c2pa-python` is different — it also drew "too-new" and
"no-repository," and I resolved both by hand (checked `pip index versions` for release history,
checked the WebSearch-found GitHub org): it is a real, actively-maintained, official CAI package.
Still, because it is the module that performs REQ-002's compliance-critical write, the planner should
gate it behind a `checkpoint:human-verify` regardless of my resolution.

**`@higgsfield/cli`'s postinstall (`install.js`) was read in full this session, not merely flagged.**
It downloads exactly one release tarball from `github.com/higgsfield-ai/cli/releases/download/v{VERSION}/...`
(the same org the npm registry's own `repository.url` points to), extracts one named binary in-process
(a hand-rolled tar reader, with a comment explaining it avoids shelling out to `tar` because Windows
drive-letter paths get misread as remote-host specs), and does nothing else — no credential access,
no unrelated network calls. This is the same "npm package wraps a native binary, postinstall fetches
it from the project's own GitHub releases" pattern used by `esbuild`, `swc`, and similar tools. Recorded
as directly verified rather than left as a generic "postinstall scripts are risky" flag.

## Architecture Patterns

### System Architecture Diagram

```
 APScheduler trigger (Stage 4: Generation)
            |
            v
 +---------------------------+
 | Pipeline stage (Python)   |
 | generation/orchestrate.py |
 +---------------------------+
     |            |
     | (a) ensure workspace selected (idempotent, cheap)
     | (b) cost dry-run:  hf.exe generate cost <job_type> ...  --json
     |        -> write PRE-FLIGHT estimate, check REQ-009 cap via db/spend_guard
     v
 +--------------------------------------------------------+
 | fingerprint credentials.json  (before)                  |
 +--------------------------------------------------------+
     |
     v
 hf.exe generate create <job_type> --prompt "..." --json   <-- SUBPROCESS, no shell,
     |                                                          absolute path, USERPROFILE
     v                                                          env override
 job_id  ---------->  write generation_jobs row (status=submitted, request_json)
     |
     v
 hf.exe generate get <job_id> --json   (polled on a later stage tick; REQ-014-safe:
     |                                   crash between submit and poll just re-polls)
     v
 raw media (image/video) downloaded from Higgsfield's result URL
     |
 +--------------------------------------------------------+
 | fingerprint credentials.json  (after) -> compare;        |
 | mismatch = a refresh happened silently -> log event,     |
 | verify the new file still parses & has both tokens       |
 +--------------------------------------------------------+
     |
     v
 +-------------------------+     +---------------------------+
 | Pillow: composite text, |---->| ffmpeg: shot assembly,     |
 | logo, CTA (REQ-025)     |     | caption burn-in, cover     |
 | on IMAGE variants       |     | frame (VIDEO variants)     |
 +-------------------------+     +---------------------------+
     |                                       |
     +-------------------+-------------------+
                          v
              +---------------------------+
              | FIVE QA GATES (REQ-018),  |
              | run in this order:        |
              | 1. ffprobe spec validate  |  <- cheapest, fails fast
              | 2. phash dedup            |  <- local, cheap
              | 3. Haiku 4.5: vision QA + |
              |    aesthetic score (1 call)|
              | 4. Haiku 4.5: safety/NSFW |
              |    (separate call)        |
              +---------------------------+
                          |
                     all 5 pass?
                     /         \
                   no           yes
                    |             |
              dead_letter    +--------------------------+
              (REQ-030)      | c2pa-python: embed        |
                             | manifest as the LAST      |
                             | write, on the FINAL bytes |
                             +--------------------------+
                                          |
                                          v
                             publish.upload.upload_asset()
                             (Phase 2's existing Supabase
                              Storage bucket, unchanged)
                                          |
                                          v
                             content_variants.asset_path set,
                             is_selected=true
                                          |
                                          v
                             existing Phase 2 path: ops.submit
                             -> approval -> publish/guard.py
                             -> Zernio -> publications
```

### Recommended Project Structure

```
generation/
├── __init__.py
├── higgsfield_cli.py     # GenerationPort adapter: subprocess wrapper around hf.exe,
│                         # credential fingerprint-guard, cost dry-run helper
├── briefs.py             # build_generation_brief(): the REQ-025 "builder refuses" gate
│                         # (mirrors connectors/payload_builders.py's _reject_* pattern)
├── compositing.py        # Pillow overlay: text/logo/CTA onto a generated background
├── assembly.py           # ffmpeg shot assembly: concat, caption burn-in, cover frame
├── qa_gates.py           # the five gates, in cheapest-first order
├── c2pa_embed.py         # LAST-step manifest embed, image and video variants
└── voices.py             # optional: Higgsfield `voices` TTS wrapper for REQ-026 audio

connectors/
├── ports.py              # GenerationPort ALREADY DEFINED here (submit/poll) — Phase 3
│                         # implements it, does not redesign it
└── fakes/
    └── fake_higgsfield.py # contract-grounded fake, FailMode-driven, mirrors fake_zernio.py
```

### Pattern 1: GenerationPort over a black-box CLI (submit/poll, not blocking `--wait`)

**What:** `connectors/ports.py` already defines `GenerationPort` with `submit(request) -> dict` and
`poll(job_id) -> dict` as two separate calls, specifically because "a generation job outlives a
pipeline stage and must survive the orchestrator restarting (REQ-014)." The Higgsfield CLI's own
`generate create` (returns a job id) and `generate get <id>` / `generate wait <id>` verbs map onto
this split with no impedance mismatch.

**When to use:** Every Higgsfield call from production code. Never use `generate create --wait`
(which blocks the calling process until the job finishes) in the pipeline stage itself — that ties up
a stage for the full generation wall-clock time (video jobs can run minutes) and violates the same
principle REQ-014's crash-resume design protects everywhere else: if the process is killed while
blocked on `--wait`, there is no job id persisted anywhere to resume from.

**Example (submit half):**
```python
# Source: this session's direct CLI probing (higgsfield generate create --help,
# higgsfield generate --help). Job-type slugs verified live via
# `higgsfield model list --image` / `--video` this session.
import json
import os
import subprocess

HF_EXE = r"C:\Users\dangh\AppData\Roaming\npm\node_modules\@higgsfield\cli\vendor\hf.exe"
OPERATOR_PROFILE = r"C:\Users\dangh"  # see "The USERPROFILE Problem" below

def _hf_env() -> dict[str, str]:
    env = os.environ.copy()
    # Go's os.UserHomeDir() on Windows reads USERPROFILE. LocalSystem's own
    # USERPROFILE resolves to C:\WINDOWS\system32\config\systemprofile, which
    # holds no ~/.config/higgsfield/ at all -- this is SPIKE-001's finding,
    # carried into the actual subprocess call rather than left as a note.
    env["USERPROFILE"] = OPERATOR_PROFILE
    return env

def submit(job_type: str, prompt: str, **params: str) -> dict:
    args = [HF_EXE, "generate", "create", job_type, "--prompt", prompt, "--json"]
    for key, value in params.items():
        args += [f"--{key.replace('_', '-')}", str(value)]
    result = subprocess.run(
        args, capture_output=True, text=True, timeout=60, env=_hf_env(),
    )
    if result.returncode != 0:
        raise RuntimeError(f"higgsfield submit failed: {result.stderr.strip()}")
    return json.loads(result.stdout)  # contains the job id to persist
```

**Example (cost dry-run, safe — creates no job):**
```bash
# [V, this session] — measured directly, no job created, no credits spent:
higgsfield generate cost nano_banana_pro --prompt "test product photo"    # -> 2 credits
higgsfield generate cost seedream_v4_5 --prompt "test product photo"     # -> 1 credits
higgsfield generate cost text2image_soul_v2 --prompt "test product photo" # -> 0.12 credits
higgsfield generate cost kling3_0 --prompt "test" --aspect-ratio 9:16 \
    --mode std --sound off                                                # -> 6.25 credits (5s)
higgsfield generate cost kling3_0 --prompt "test" --aspect-ratio 9:16 \
    --mode std --sound off --duration 10                                  # -> 12.5 credits (10s,
                                                                            #    confirms exact
                                                                            #    linear scaling)
```

### Pattern 2: Fingerprint-wrap every CLI invocation for credential-change detection

**What:** `connectors/tiktok_oauth.py`'s write-ahead pattern assumes OUR code initiates the refresh
(`begin_intent` before the POST, `clear_intent` after). Higgsfield's CLI does not give us that
control point — as measured this session, a plain **read-only** `workspace list` call silently
triggered a token refresh with no explicit "refresh" verb invoked. The adaptation: treat every CLI
invocation, not just explicit auth commands, as a potential credential-mutating event, and wrap it in
a before/after check rather than a before/after *intent*.

**When to use:** Every `hf.exe` subprocess call in production.

**Example:**
```python
# Adapting connectors/tiktok_oauth.py's _fingerprint() convention -- never handle
# or log a raw token value.
import hashlib
import json

CRED_PATH = r"C:\Users\dangh\.config\higgsfield\credentials.json"

def _fingerprint(value: str | None) -> str | None:
    if not value:
        return None
    return hashlib.sha256(value.encode("utf-8")).hexdigest()[:12]

def _snapshot() -> dict:
    try:
        with open(CRED_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return {
            "access_fp": _fingerprint(data.get("access_token")),
            "refresh_fp": _fingerprint(data.get("refresh_token")),
            "expires_at": data.get("expires_at"),
        }
    except (OSError, json.JSONDecodeError):
        # A crash mid-write by the CLI itself would show up here as unparsable
        # JSON. This IS the detection REQ-015's sibling problem needs -- log
        # and page, do not silently proceed on a possibly-torn file.
        return {"access_fp": None, "refresh_fp": None, "expires_at": None,
                "unreadable": True}

def call_with_credential_watch(fn, *args, **kwargs):
    before = _snapshot()
    result = fn(*args, **kwargs)
    after = _snapshot()
    if after.get("unreadable"):
        raise RuntimeError(
            "credentials.json unreadable immediately after an hf.exe call -- "
            "possible torn write mid-refresh. PAGE, do not retry blindly."
        )
    if before != after:
        # log_event(conn, "higgsfield.credential_rotated", before=before, after=after)
        # [V, this session]: this DOES happen on ordinary read calls, not only
        # on generation calls. Never assume a "read-only" invocation is credential-safe.
        pass
    return result
```

### Pattern 3: The REQ-025 "builder refuses" gate, mirroring `connectors/payload_builders.py`

**What:** `connectors/payload_builders.py` already establishes the precedent this project uses for
"refuse a structurally wrong construction before it reaches the network" —
`_reject_disclosure_override`, `_reject_link_medium`. REQ-025 needs the identical shape: a
`build_generation_brief()` that raises if a caller tries to smuggle literal render-this-text
instructions into a Higgsfield prompt.

**When to use:** The single choke point through which every generation request's `prompt` string is
constructed. No other code path may build a Higgsfield `--prompt` argument directly.

**Example:**
```python
# Mirrors connectors/payload_builders.py's _refuse pattern and FOREIGN_TRACK_FIELDS
# precedent: a static, explicit deny-list checked at the ONE choke point, plus a
# structural test (see Enforcing REQ-025 below) that nothing bypasses it.
_TEXT_RENDER_MARKERS = (
    "text that says", "with the caption", "logo reading", "words on the image",
    "written text", "typography reading", "render the text",
)

class GenerationBriefRefused(ValueError):
    reason = "text_render_instruction"

def build_generation_brief(job_type: str, scene_prompt: str, **params) -> dict:
    lowered = scene_prompt.casefold()
    for marker in _TEXT_RENDER_MARKERS:
        if marker in lowered:
            raise GenerationBriefRefused(
                f"generation brief contains a text-render instruction ({marker!r}). "
                f"REQ-025: all text/logo/CTA is composited programmatically after "
                f"generation, never requested from the model."
            )
    return {"job_type": job_type, "prompt": scene_prompt, **params}
```

### Anti-Patterns to Avoid

- **Calling `higgsfield` (bare command) or `hf.exe` via the `.cmd`/Node wrapper in production:**
  works interactively, fails on the service account (see Common Pitfalls). Use the absolute path to
  `vendor/hf.exe`.
- **Embedding C2PA on the raw model output, before compositing/encoding:** the manifest will not
  describe the bytes that actually get published; see "C2PA: Embed Last, Not First."
- **Using `generate create --wait` from the pipeline stage:** blocks a stage for the generation's
  full wall-clock duration and defeats REQ-014's crash-resume design for this stage.
- **Trusting the pricing-page credit table over a live `generate cost` dry-run:** confirmed this
  session that Kling 3.0's actual cost depends on `mode`/`sound`/`duration` in ways the static table
  does not fully capture (see "Cost Ledger Integration").
- **Standing up a CLIP/torch aesthetic-scoring pipeline:** duplicates a capability CLAUDE.md already
  assigns to Haiku 4.5, adds a multi-hundred-MB dependency to a CPU-only Windows service for no
  measured benefit.

## Don't Hand-Roll

| Problem | Don't Build | Use Instead | Why |
|---------|-------------|-------------|-----|
| Aesthetic quality scoring | A CLIP+MLP predictor pipeline (LAION aesthetic-predictor `[E]`) | One structured Haiku 4.5 call, same call as vision QA | CLAUDE.md already assigns "all classification/tagging/moderation" to Haiku 4.5; a second ML stack is a duplicated, unbudgeted capability |
| Safety/NSFW moderation | A bespoke classifier or a new vendor integration | Haiku 4.5 structured call (optionally backstopped by the free OpenAI moderation endpoint, no SDK needed — plain `httpx`) | Same reasoning; this is explicitly the "moderation" CLAUDE.md names |
| Perceptual duplicate detection | A hand-rolled DCT/hash function | `imagehash` (pHash/dHash) | Mature, ~10 years of edge-case handling (rotation tolerance, hash distance thresholds); a hand-rolled version WILL miss cases this library already handles |
| C2PA manifest construction | Hand-writing JUMBF boxes / manifest JSON | `c2pa-python` (official CAI binding) | The spec (C2PA 2.x) is large and versioned; a hand-rolled manifest is very likely to fail Meta's own validator even if it "looks right" |
| Video spec inspection (codec, resolution, duration) | Parsing container bytes directly, or trusting a Python video library's summary | `ffprobe -show_format -show_streams -of json` | ffprobe is the reference implementation platforms themselves use for validation; anything else is a second, weaker implementation of the same fact-finding |
| Async job polling / crash-safety around a long-running external call | A bespoke retry loop with sleep() | The already-defined `GenerationPort.submit`/`poll` split + `generation_jobs` row as the durable handle | REQ-014 exists precisely so a job outlives the process; reinventing polling inline in the stage function loses that property |

**Key insight:** this phase's biggest hand-rolling risk is not a missing library, it is
**duplicating a decision the project already made**. CLAUDE.md pre-assigns Haiku 4.5 to exactly the
classification tasks three of the five QA gates need. The temptation, reading REQ-018's language
("CLIP-based aesthetic predictor," "a moderation API"), is to treat those as separate procurement
decisions. They are not — they are descriptions of a capability this stack already owns under a
different name.

## Common Pitfalls

### Pitfall 1: The npm global bin directory is not on LocalSystem's PATH

**What goes wrong:** A subprocess call to the bare string `"higgsfield"` works perfectly in every
interactive shell (this session proved it dozens of times) and then raises `FileNotFoundError` the
moment it runs under the production service account.

**Why it happens:** `npm install -g` on Windows installs shims into
`%APPDATA%\npm` (here, `C:\Users\dangh\AppData\Roaming\npm`), which `npm` adds to the **user**
`PATH` environment variable. `[V, this session]` — directly queried both — the **machine**-scoped
`PATH` (what `LocalSystem`'s process environment inherits, same mechanism CLAUDE.md deviation 3
already documents for the DPAPI secrets store) does **not** contain this directory:

```
Machine PATH: ...C:\WINDOWS\system32;C:\WINDOWS;...C:\Program Files\Git\cmd;C:\Program Files\nodejs\
User PATH:    C:\Users\dangh\AppData\Local\Microsoft\WindowsApps;...;C:\Users\dangh\AppData\Roaming\npm;...
```

**How to avoid:** Do not rely on PATH resolution at all. Call the concrete binary that the npm shim
itself invokes — found by reading `higgsfield.cmd` this session, which resolves to
`node_modules/@higgsfield/cli/bin/higgsfield.js`, which in turn is a thin Node wrapper around a
**vendored native binary**:
`C:\Users\dangh\AppData\Roaming\npm\node_modules\@higgsfield\cli\vendor\hf.exe`. `[V, this session]`
— invoking `hf.exe` directly produces byte-identical `--version`/`--help` output to the `higgsfield`
shim, and needs no Node runtime at call time (Node was only needed for the original
`npm install -g`'s postinstall download step). This also sidesteps a second, smaller problem: `.cmd`
files need `shell=True` or an explicit `cmd /c` wrapper to invoke from Python's `subprocess` module,
which raises its own argument-quoting concerns for prompt text containing quotes/special characters
— calling the native `.exe` avoids that entirely.

**Warning signs:** Works when a developer runs the pipeline manually (their shell has the user PATH);
fails silently or loudly the first time it runs under the NSSM service.

### Pitfall 2: `USERPROFILE` resolution — the credential file "doesn't exist" under LocalSystem

**What goes wrong:** Even after fixing Pitfall 1, `hf.exe` reports it is not authenticated when run
as LocalSystem.

**Why it happens:** SPIKE-001 already found this and it is carried forward as given, not
re-litigated: Go's home-directory resolution under LocalSystem lands on
`C:\WINDOWS\system32\config\systemprofile`, which has no `.config\higgsfield\` at all — even though
the ACL on the OPERATOR's actual credential file already grants `NT AUTHORITY\SYSTEM` FullControl (a
permission problem this is not).

**How to avoid:** Set the `USERPROFILE` environment variable explicitly on the subprocess call to the
operator's real profile path before invoking `hf.exe` (see Pattern 1's `_hf_env()`). This is a
narrower, cheaper fix than copying the credential file into SYSTEM's own profile (which would create
a second copy that can drift from the one the interactive CLI updates) — env-var override on a single
subprocess call is the standard technique SPIKE-001 itself lists.

**Warning signs:** `higgsfield account status` / any `generate` call returns an auth error specifically
under the service account but not under the operator's own interactive session.

### Pitfall 3: A CLI call needs a workspace selected — a THIRD, separate piece of local state

**What goes wrong:** `generate`, `model list`, and `upload` all fail with
`Error: No workspace selected. Hint: Run: hf workspace set <workspace_id>` — even with valid, fresh
credentials.

**Why it happens:** `[V, this session]` — workspace selection is **not** stored in `credentials.json`.
It lives in a sibling file, `~/.config/higgsfield/config.json` (61 bytes,
`{"workspace_id": "..."}`), only created once `higgsfield workspace set <id>` is run. A fresh
credential (e.g., after a forced re-login) does not imply a workspace is selected.

**How to avoid:** The generation stage should call `workspace set <known-id>` as an idempotent
preamble (or a startup health check should verify `config.json` exists and contains the expected
workspace id), rather than assuming a one-time interactive setup is durable. Since this write is to a
tiny local file with no credential content, there is no rotation/crash-safety concern analogous to
Pitfall in Pattern 2 — it is simply state that must be (re-)established, not state that must be
protected.

**Warning signs:** Every `model`/`generate`/`upload` command fails identically regardless of
credential freshness; `account status` may behave differently from `workspace list` here too — the
spike's own transcript notes `account status` "fails early on `No workspace selected` before reaching
the API," so do not use it as the credential-liveness probe; use `workspace list`, which does not
require a workspace to already be selected.

### Pitfall 4: C2PA embedded before compositing/encoding does not survive to publish

**What goes wrong:** REQ-002's C2PA half is verified as "present" in code review but the manifest
fails to validate (or is simply absent) on the bytes that actually reach Zernio/Meta.

**Why it happens:** A C2PA manifest's core binding is a cryptographic hash over the exact file bytes
it was signed against `[E, spec.c2pa.org + opensource.contentauthenticity.org — the durable-credentials
feature exists specifically because plain manifests do not survive common transforms]`. Pillow's
default `.save()` and ffmpeg's re-encode both produce a **new** byte sequence — even a lossless
resave can restructure the container — so a manifest signed on the raw Higgsfield output describes a
file that no longer exists once compositing or shot assembly runs.

**How to avoid:** Embed the manifest as the literal last write in the pipeline — after Pillow
compositing, after ffmpeg shot assembly/encoding, on the exact bytes about to be uploaded to
Supabase Storage. Nothing may touch the file after the C2PA embed step. Add a same-process
self-check immediately after embedding (read the manifest back and confirm it parses) rather than
trusting the embed call's return code alone.

**Warning signs:** A C2PA validator (or Meta's own "AI Info" label) does not appear on a live post
despite the code apparently calling the embed function — check WHERE in the pipeline the call sits
before assuming the library is broken.

### Pitfall 5: `content_variants.qa_json` and `generation_jobs.cost_usd` are the only places this data can legitimately live — do not invent a parallel table

**What goes wrong:** A tempting but wrong instinct is to create a new `qa_results` table for the five
gates' verdicts.

**Why it happens:** `[V, db/migrations/002_full_schema.sql:360]` — `content_variants` already carries
`qa_json JSONB NOT NULL DEFAULT '{}'`, exactly sized for "the five gates' pass/fail and scores, keyed
by gate name." A second table would need its own FK back to `content_variants` and would fragment a
one-row-per-variant fact across two tables for no benefit.

**How to avoid:** Write gate results as `{"vision_qa": {...}, "aesthetic": {...}, "safety": {...},
"phash": {...}, "spec": {...}}` into the existing `qa_json` column.

## Code Examples

### Verified image job types, costs, and prompts (this session, `--json` output elided for brevity)

```bash
# [V, this session] -- all confirmed live via `higgsfield model list --image` with a
# workspace selected. Job type slugs are the CANONICAL values; do not guess from
# marketing names.
nano_banana_pro       # "Nano Banana Pro" -- CLAUDE.md's hero/text/logo model
seedream_v4_5         # "Seedream 4.5"    -- CLAUDE.md's bulk workhorse. RESOLVES a
                      #   spike-flagged ambiguity: Seedream 4.5, 5.0 Lite AND 5.0 Pro
                      #   are all live simultaneously; the decided stack name is
                      #   directly buildable, no substitution needed.
text2image_soul_v2    # "Higgsfield Soul 2.0" -- cheapest at 0.12 credits/image [V]
```

### ffprobe spec-validation gate (REQ-018 gate 5)

```python
# Source: standard ffprobe JSON output shape; hard-coded spec table per the brief's
# own description ("9:16, 1080x1920, H.264+AAC, duration and file size within
# platform limits"). ffprobe/ffmpeg binaries are NOT installed on this machine --
# see Environment Availability before assuming this runs out of the box.
import json
import subprocess

FFPROBE = r"C:\ProgramData\media-system\ffmpeg\bin\ffprobe.exe"  # see Environment Availability

def probe(path: str) -> dict:
    result = subprocess.run(
        [FFPROBE, "-v", "error", "-print_format", "json",
         "-show_format", "-show_streams", path],
        capture_output=True, text=True, timeout=30,
    )
    if result.returncode != 0:
        raise RuntimeError(f"ffprobe failed: {result.stderr.strip()}")
    return json.loads(result.stdout)

REQUIRED_SPEC = {
    "video_codec": "h264", "audio_codec": "aac",
    "width": 1080, "height": 1920, "aspect": "9:16",
    "max_duration_s": 60, "max_file_mb": 287,  # platform limits -- confirm per channel
}

def validate_spec(path: str) -> list[str]:
    """Returns a list of violations; empty list = passes. A deliberately-failing
    artifact for testing: encode any clip at 1280x720 -- width/height will mismatch."""
    data = probe(path)
    violations = []
    streams = {s["codec_type"]: s for s in data.get("streams", [])}
    v = streams.get("video", {})
    if v.get("codec_name") != REQUIRED_SPEC["video_codec"]:
        violations.append(f"video codec {v.get('codec_name')!r} != h264")
    if int(v.get("width", 0)) != REQUIRED_SPEC["width"] or \
       int(v.get("height", 0)) != REQUIRED_SPEC["height"]:
        violations.append(f"resolution {v.get('width')}x{v.get('height')} != 1080x1920")
    return violations
```

### Haiku 4.5 vision QA + aesthetic score, one structured call (REQ-018 gates 1+2)

```python
# Source: this project's existing pattern for structured-output agent calls
# (REQ-030: "Agents return schema-validated Pydantic objects, never prose").
# Model assignment per CLAUDE.md: "Haiku 4.5 for ... all classification/tagging/
# moderation."
from pydantic import BaseModel, Field

class VisionQAResult(BaseModel):
    garbled_text: bool
    visible_artifacts: bool
    warped_logo: bool
    brand_color_match: bool
    aesthetic_score: int = Field(ge=1, le=10)
    passes: bool  # derived: no structural fault AND aesthetic_score >= gate threshold

# Deliberately-failing test artifact: request a generation with an intentionally
# garbled overlay (e.g., composite jumbled characters via Pillow) and assert
# garbled_text=True, passes=False.
```

### Safety/NSFW as its own call, not folded into the vision-QA prompt (REQ-018 gate 3)

```python
class SafetyResult(BaseModel):
    contains_minor: bool          # config/assets/ginrummysuper.yaml's hard 18+ rule
    nsfw: bool
    gambling_positioning_violation: bool  # reads the image, not just the caption --
                                            # HANDOFF's carried-forward finding: St
                                            # Patrick's iconography IS the banned
                                            # luck framing while text passes every
                                            # filter
    passes: bool

# Deliberately-failing artifact: generate with a prompt that requests a child's
# likeness (per HANDOFF's own flagged Grandparents Day hazard) and assert
# contains_minor=True, passes=False. This is a REAL, not hypothetical, failure
# mode this exact asset's calendar can produce.
```

## State of the Art

| Old Approach | Current Approach | When Changed | Impact |
|--------------|------------------|---------------|--------|
| Higgsfield Cloud API + `higgsfield-client` Python SDK (ROADMAP's written scope) | Higgsfield Studio via MCP/CLI (`@higgsfield/cli`, `vendor/hf.exe`) | CLAUDE.md deviation 5, confirmed by SPIKE-001 2026-09-01/02 | The Cloud API is a separate, unpriced billing surface; the operator's actual subscription (Ultra) is only reachable through the consumer product's CLI/MCP path. Building against the SDK would integrate against an account that does not exist |
| `openai-whisper` | `faster-whisper` (CTranslate2) | Ongoing since ~2023, still the current recommendation `[E]` | 2-4x CPU speedup, same accuracy, smaller memory footprint — relevant because this is a CPU-only Windows service |
| Plain C2PA manifest embedding assumed sufficient | Durable Content Credentials (watermarking) as the industry's own answer to non-survival | Adobe/Digimarc interoperability demo, ongoing `[E]` | Out of reach for this project (needs a watermarking vendor partnership) — the actionable takeaway is pipeline ORDERING (embed last), not adopting watermarking |

**Deprecated/outdated:**
- `higgsfield-client` (PyPI): not deprecated by its maintainers, but **wrong for this project** —
  targets Cloud API credentials this project does not have and will not obtain (per D-29/D-30's
  `bridge`-shaped preference for avoiding extra vendor relationships, and per the operator's own
  2026-09-01 decision to drive Studio via MCP/CLI instead).

## Assumptions Log

| # | Claim | Section | Risk if Wrong |
|---|-------|---------|---------------|
| A1 | The Higgsfield refresh token's *predecessor* is invalidated once rotated (true single-use), not merely "the value changes but the old one still works for a grace period" | Credential Lifecycle / Pattern 2 | If wrong (old token still valid), no harm — the write-ahead design is still correct, just conservative. If right and NOT designed for, a crash mid-rotation could strand the account exactly as REQ-015 describes for TikTok. Recommend: design as if true (as HANDOFF/STATE already direct), no further verification needed before planning |
| A2 | `vendor/hf.exe`'s location relative to the npm package root is stable across Higgsfield CLI version upgrades | Common Pitfall 1 / Pattern 1 | If the vendor restructures the npm package layout, the hardcoded absolute path breaks silently (subprocess `FileNotFoundError`). Mitigate with a startup health check that runs `hf.exe --version` and fails loudly rather than assuming the path is correct forever |
| A3 | Kling 3.0's `mode` parameter values (`std`/`pro`/`4k`) map onto the pricing page's `720p`/`1080p`/`4K` labels in the specific way CLAUDE.md's stack line implies ("Kling 3.0 1080p 8 credits/5s") | Cost Ledger Integration / Common Pitfall (cost table) | Low risk if the planner follows this research's own recommendation (live `generate cost` dry-run before every submit, never a static table) — the ambiguity becomes moot. Risk only manifests if a plan hardcodes "mode=pro is 1080p" as a fact |
| A4 | A plain (non-watermarked) C2PA manifest genuinely fails validation after a subsequent Pillow/ffmpeg transform, rather than merely "the spec allows it to fail" | C2PA: Embed Last, Not First | If the real behavior is more forgiving than assumed (e.g., some resave paths preserve enough), embedding last is still strictly safer and costs nothing extra — this assumption only matters if someone argues for reverting to embed-first, which this research recommends against regardless |
| A5 | Whether Phase 3 needs to enforce the asset-level `€500/mo` budget (`config/assets/ginrummysuper.yaml`) as a SEPARATE circuit breaker from the portfolio-wide `spend_cap_usd: 300 / 7 days` already in `config/invariants.yaml` | Cost Ledger Integration | If left unaddressed, the code-level breaker (≈$1,287/mo effective, by design "a runaway detector, not a budget" per that file's own comment) will not trip until well past the operator's stated per-asset ceiling. Not a Phase-3-blocking gap today (one asset only, and the global cap is a safety net, not the budget), but should be an explicit planner decision rather than a silent gap — see Open Questions |
| A6 | The `@higgsfield/cli` npm package's postinstall behavior (verified benign this session) will remain benign across future version upgrades | Package Legitimacy Audit | Low — this is a one-time read of the CURRENT version's `install.js`. A future `npm update -g @higgsfield/cli` on the production machine should re-read `install.js` before trusting it again, same discipline as any supply-chain-sensitive dependency |

## Open Questions

1. **How should Higgsfield credit consumption map to `cost_ledger.cost_usd` (NUMERIC, REQ-009)?**
   - What we know: credits are a bundled subscription resource (Ultra: $99/mo annual for a base
     3,000-6,000-9,000 credit tier `[V, SPIKE-001]`), not metered per-call dollars. `generate cost`
     gives a live, accurate CREDIT figure per call, never a dollar figure.
   - What's unclear: whether `cost_ledger` should record (a) a derived $/credit rate off the plan
     price (creates a number that moves if the plan tier changes), (b) $0 marginal cost with credits
     tracked in a separate column/field (cost_ledger's schema as read this session has no credits
     column — `[V, db/migrations/002_full_schema.sql:630-644]`, it is `amount_usd NUMERIC`-only,
     `[E]` per the comment "MONEY. NUMERIC, never DOUBLE PRECISION" pattern seen on `generation_jobs.cost_usd`
     too), or (c) a schema addition for a `credits_consumed` field alongside a derived-USD figure.
   - Recommendation: raise this to the operator/planner explicitly rather than picking silently —
     it is a governance choice (how "spend" is defined for a subscription resource), not a technical
     one.

2. **Does Phase 3 need a per-asset spend cap, or does the portfolio-wide `invariants.yaml` cap
   suffice for now?**
   - What we know: `config/invariants.yaml` holds exactly one `(spend_cap_usd, spend_cap_window_days)`
     pair, read by `db/spend_guard.py`'s `check_stage_launch`, which CAN be scoped to `asset_id` in
     its query but reads the SAME global threshold for every asset. There is currently exactly one
     asset (`ginrummysuper`).
   - What's unclear: whether the operator wants the `€500/mo` figure in
     `config/assets/ginrummysuper.yaml` enforced in code now, or whether it remains an informational
     ceiling until a second asset makes the distinction matter.
   - Recommendation: flag for the operator per CLAUDE.md's "Ask before... anything the brief flagged
     as needing live verification" — this is closer to that than to a default technical choice.

3. **Should the safety/NSFW gate be Haiku 4.5 alone, or Haiku 4.5 plus a free defense-in-depth
   moderation call, given this asset's explicit hard 18+/no-minors rule?**
   - What we know: CLAUDE.md assigns moderation to Haiku 4.5. OpenAI's `omni-moderation-latest` is
     free for API users and accepts images `[E]`.
   - What's unclear: whether stacking a second, purpose-built moderation model is worth the extra
     latency/call for a brand where a single miss (a generated image reading as depicting a minor)
     is a genuinely serious compliance failure, not merely a quality miss.
   - Recommendation: present both options to the planner; this is a risk-tolerance call, not a
     capability gap either way handles.

## Environment Availability

| Dependency | Required By | Available | Version | Fallback |
|------------|------------|-----------|---------|----------|
| Node.js | Higgsfield CLI's original install (not needed at call time) | Yes `[V, this session]` | v24.13.1 | — |
| npm | Higgsfield CLI install/upgrade | Yes `[V, this session]` | 11.8.0 (11.19.1 available) | — |
| Higgsfield CLI (`hf.exe`) | All generation, cost estimation, TTS voices | Yes `[V, this session]` | 1.1.24, built 2026-08-29 | — |
| Python | The whole pipeline | Yes `[V, this session]` | 3.14.3, matches `requirements.txt`'s stated target | — |
| **ffmpeg** | Shot assembly, caption burn-in, audio mixing | **No** `[V, this session — command not found, and `winget list` finds nothing installed]` | — | See below — this BLOCKS gate 5 and shot assembly entirely until resolved |
| **ffprobe** | REQ-018 gate 5 (spec validation) | **No** `[V, this session]` (ships alongside ffmpeg, same binary distribution) | — | Same fallback as ffmpeg |
| winget | Potential ffmpeg install path | Yes, but no ffmpeg package currently installed via it | — | `winget install Gyan.FFmpeg` requires the operator to run it (may need elevation depending on install scope) |
| choco (Chocolatey) | Alternative ffmpeg install path | **No** `[V, this session — command not found]` | — | Not available on this machine |
| `imageio-ffmpeg` (pip) | Dev-only ffmpeg (NOT ffprobe) | Not installed, but installable, no admin rights needed `[E]` | 0.6.0 on PyPI | Bundles `ffmpeg` only — does not solve gate 5's `ffprobe` need |
| A machine-wide, LocalSystem-reachable ffmpeg+ffprobe pair | Production shot assembly + gate 5 | **No** — this is the actual production requirement and it does not exist yet | — | Recommended: download the official Windows static build (gyan.dev, linked from ffmpeg.org) once, extract to `C:\ProgramData\media-system\ffmpeg\bin\` (same ACL'd, machine-scoped location pattern CLAUDE.md deviation 3 already established for secrets), reference by absolute path in code — no PATH dependency, no pip wrapper, no per-service-account install step |

**Missing dependencies with no fallback:** none — ffmpeg/ffprobe has a clear, low-cost fallback
(manual static-build download to a fixed, ACL'd path), it is just not yet done. This blocks Phase 3
execution (not planning) until the operator or an early plan task performs the one-time download.

**Missing dependencies with fallback:**
- ffmpeg/ffprobe — see above. This should likely be an explicit early task in the plan (Wave 0-style
  environment setup), not assumed present.

## Validation Architecture

### Test Framework

| Property | Value |
|----------|-------|
| Framework | pytest (already configured, `[V, pyproject.toml:1-14]`) |
| Config file | `pyproject.toml` — `pythonpath=["."]`, `testpaths=["tests"]`, `asyncio_mode="auto"`, a `slow` marker for subprocess/network-heavy tests |
| Quick run command | `.venv\Scripts\python.exe -m pytest tests/ -q -m "not slow"` |
| Full suite command | `.venv\Scripts\python.exe -m pytest tests/ -q -m "slow or not slow"` |

### Phase Requirements → Test Map

| Req ID | Behavior | Test Type | Automated Command | File Exists? |
|--------|----------|-----------|-------------------|-------------|
| REQ-018 (gate 1+2) | Vision QA + aesthetic score via Haiku 4.5 structured output | unit (mocked SDK response) + slow (live call, deliberately-failing artifact) | `pytest tests/test_qa_gates_vision.py -x` | ❌ Wave 0 |
| REQ-018 (gate 3) | Safety/NSFW rejects a deliberately unsafe artifact | unit + slow | `pytest tests/test_qa_gates_safety.py -x` | ❌ Wave 0 |
| REQ-018 (gate 4) | phash rejects a near-duplicate against the rolling per-asset window | unit | `pytest tests/test_qa_gates_phash.py -x` | ❌ Wave 0 |
| REQ-018 (gate 5) | ffprobe rejects a wrong-resolution/wrong-codec artifact | unit (requires ffmpeg/ffprobe present — see Environment Availability) | `pytest tests/test_qa_gates_spec.py -x` | ❌ Wave 0 |
| REQ-025 | `build_generation_brief` refuses a text-render instruction; structural test asserts no other code path constructs a Higgsfield prompt | unit + static/AST (mirrors `tests/test_permission_discipline.py`'s style) | `pytest tests/test_generation_brief.py tests/test_no_text_render_bypass.py -x` | ❌ Wave 0 |
| REQ-026 | No publish payload references a platform-native audio id; every video's audio traces to a `generation_jobs` row | unit | `pytest tests/test_audio_rights.py -x` | ❌ Wave 0 |
| REQ-002 (C2PA) | Final artifact bytes carry a manifest that (a) exists and (b) validates, AFTER compositing and encoding | unit (embed on a fixture, then re-read) | `pytest tests/test_c2pa_embed.py -x` | ❌ Wave 0 |
| REQ-009 (generation calls) | Every `hf.exe` submit writes `cost_ledger` before/around the call | unit (fake `GenerationPort`) | `pytest tests/test_generation_cost_ledger.py -x` | ❌ Wave 0 |
| Credential lifecycle (this research's #1 finding) | A crash mid-CLI-call leaves a DETECTABLE state (torn/changed credentials.json), not a silent one | unit (fixture credential file, simulated crash via injected exception) | `pytest tests/test_higgsfield_credential_watch.py -x` | ❌ Wave 0 |

### Sampling Rate
- **Per task commit:** `.venv\Scripts\python.exe -m pytest tests/ -q -m "not slow"`
- **Per wave merge:** full suite including `slow`-marked live-CLI/live-Haiku tests
- **Phase gate:** Full suite green before `/gsd:verify-work`

### Wave 0 Gaps
- [ ] `tests/test_qa_gates_vision.py`, `tests/test_qa_gates_safety.py`, `tests/test_qa_gates_phash.py`,
      `tests/test_qa_gates_spec.py` — one per gate, each with a deliberately-failing fixture
- [ ] `tests/test_generation_brief.py` + `tests/test_no_text_render_bypass.py` — REQ-025's builder
      gate and its structural enforcement, mirroring `tests/test_permission_discipline.py`'s AST
      style
- [ ] `tests/test_c2pa_embed.py` — embed-then-reread round trip, on POST-compositing bytes
- [ ] `tests/test_higgsfield_credential_watch.py` — the fingerprint-guard from Pattern 2, including a
      simulated torn-file (mid-write crash) scenario
- [ ] `connectors/fakes/fake_higgsfield.py` — a contract-grounded `GenerationPort` fake,
      `FailMode`-driven, mirroring `connectors/fakes/fake_zernio.py`'s structure exactly (same
      `FailMode` vocabulary already defined in `connectors/ports.py`, no new modes needed)
- [ ] Framework/dependency install: `pip install Pillow==12.3.0 imagehash==4.3.2 c2pa-python==0.37.8
      faster-whisper==1.2.1` plus the ffmpeg/ffprobe environment fix (see Environment Availability)

## Security Domain

### Applicable ASVS Categories

| ASVS Category | Applies | Standard Control |
|---------------|---------|-----------------|
| V2 Authentication | Yes (Higgsfield credential) | Not our auth scheme to design (OAuth-PKCE, vendor-owned) — our obligation is detection-on-crash (Pattern 2), matching V2's session-token handling intent even though we do not issue the token ourselves |
| V3 Session Management | Partial | The credential file IS a long-lived session token analog; treat `credentials.json` with the same handling discipline as `connectors/tiktok_oauth.py` treats TikTok's (never log raw values, fingerprint only) |
| V4 Access Control | No | No new user-facing access control surface in this phase |
| V5 Input Validation | Yes | `build_generation_brief`'s deny-list (REQ-025) IS an input-validation control on what reaches an external model; Pydantic schemas (already the stack) validate every QA-gate structured response |
| V6 Cryptography | No new surface | `c2pa-python` handles its own signing internally; this phase does not hand-roll any cryptographic primitive (consistent with "Don't Hand-Roll" above) |
| V12 File/Resource Handling | Yes | Generated media files, uploaded to Supabase Storage via the EXISTING Phase 2 path (`publish/upload.py`) — no new upload surface to threat-model, but the credential file's ACL (already SYSTEM/Administrators/operator per SPIKE-001) should be re-confirmed unchanged after any CLI upgrade |

### Known Threat Patterns for this stack

| Pattern | STRIDE | Standard Mitigation |
|---------|--------|---------------------|
| A crashed/killed `hf.exe` subprocess leaves `credentials.json` torn (partial write) | Denial of Service (of the generation capability, not of the whole system) | Pattern 2's post-call read-and-parse check; treat `JSONDecodeError` as an immediate page, not a retry |
| A generation prompt is built by concatenating operator/agent-authored copy text directly into `--prompt` | Tampering (REQ-025 violation — the model renders text we did not intend it to) | `build_generation_brief`'s deny-list PLUS the structural test that nothing bypasses it (mirrors REQ-003's AST tripwire precedent already in this codebase) |
| A generated image depicting a minor (a real, documented hazard for this asset's Grandparents Day content, per HANDOFF) reaches publish | Compliance/legal exposure, not a classic STRIDE category but explicitly named in `config/assets/ginrummysuper.yaml`'s hard 18+ rule | Safety gate reads the IMAGE, not just the caption (HANDOFF's carried-forward finding); treat any `contains_minor=True` as an unconditional hard fail with no override path |
| Secrets (Higgsfield credential) leaking into logs/exceptions during subprocess error handling | Information Disclosure | Follow `connectors/tiktok_oauth.py`'s `_scrub`/`_fingerprint` precedent exactly — never let `result.stdout`/`result.stderr` from a failed `hf.exe` call be logged verbatim without scrubbing, since CLI error output could conceivably echo back part of a request that included a token if one were ever (incorrectly) passed as a CLI argument rather than read from the credential file |

## Project Constraints (from CLAUDE.md)

- **REQ-018 five gates are mandatory and individually testable** — do not collapse them into fewer
  than five distinguishable checks even where two share an underlying model call (vision QA +
  aesthetic score share one Haiku call in this research's recommendation, but must still produce two
  distinguishable, independently-testable verdicts in `qa_json`).
- **REQ-025 enforcement must be structural** ("the structural defense," matching REQ-011's own
  phrasing elsewhere in this project) — a code-review-only check is not sufficient; a test must exist
  that fails if the deny-list is bypassed.
- **REQ-002's C2PA half is now "achievable and obligatory in the same move"** per D-50 — this research
  changes WHERE it is embedded (last, not first) but does not relax the obligation.
- **Higgsfield's "unlimited" model perks do not apply on MCP/CLI** — every generation call, including
  ones for cheap models, must write `cost_ledger`. Do not special-case any model as "free."
  `[V, SPIKE-001]`.
- **D-50: every published post carries newly generated media, no exceptions, no pillar excluded** —
  Phase 3's generator is the only path to publishable media for 100% of content, not an optimization
  layer.
- **Model assignment is locked**: Haiku 4.5 for all classification/tagging/moderation in this phase;
  do not introduce a competing model or vendor for vision QA/aesthetic/safety without arguing it
  explicitly first, per CLAUDE.md's "Ask first / just do it" section.
- **Stage 4 (Generation) must be a deterministic workflow, not open-ended agent deliberation** — the
  Haiku 4.5 calls in this research are bounded, schema-constrained function calls (REQ-030 structured
  output), not a freeform agent loop. This matters for cost: "getting this wrong makes cost scale
  with post volume × 15."
- **REQ-032/D-32's `SELF_ONLY` TikTok pin and D-49's Facebook caption-disclosure requirement are
  Phase 2's concerns, unaffected by this phase** — Phase 3 produces `content_variants`, it does not
  touch the publish/guard.py enforcement point.

## Sources

### Primary (HIGH confidence — verified this session by running a command or reading a file)

- `higgsfield --help`, `higgsfield generate --help`, `higgsfield generate create/cost/wait --help`,
  `higgsfield model list --help`, `higgsfield upload --help`, `higgsfield account --help`,
  `higgsfield auth --help`, `higgsfield voices --help` — full CLI surface, this session
- `higgsfield workspace list` / `higgsfield model list --image` / `--video` / `higgsfield model get
  kling3_0` / `higgsfield generate cost <model> ...` (multiple parameter combinations) — live account
  data, this session, no jobs created
- `C:\Users\dangh\.config\higgsfield\credentials.json` and `config.json` — fingerprinted (never
  printed raw), this session, both before comparing against SPIKE-001's recorded fingerprints and
  independently via `stat`
- `C:\Users\dangh\AppData\Roaming\npm\higgsfield.cmd` and
  `node_modules\@higgsfield\cli\install.js` — read in full, this session
- `[Environment]::GetEnvironmentVariable('Path','Machine')` vs `'User'` — this session
- `pip index versions` for `c2pa-python`, `imagehash`, `faster-whisper`, `Pillow`, `imageio-ffmpeg` —
  this session, against the live PyPI index
- `npm view @higgsfield/cli version / repository.url / scripts.postinstall` — this session
- `db/migrations/002_full_schema.sql` (content_items, content_variants, generation_jobs,
  publications schemas) — read in full this session
- `connectors/ports.py`, `db/outbox.py`, `connectors/tiktok_oauth.py`, `db/spend_guard.py`,
  `publish/guard.py`, `connectors/fakes/fake_zernio.py`, `connectors/payload_builders.py`
  (structure), `ops/submit.py` (structure), `publish/upload.py` (structure) — read this session
- `.planning/spikes/001-higgsfield-economics/README.md` — read in full per required reading
- `config/assets/ginrummysuper.yaml`, `config/invariants.yaml`, `.planning/HANDOFF.md`,
  `.planning/STATE.md`, `.planning/ROADMAP.md`, `.planning/REQUIREMENTS.md`, `CLAUDE.md` — read this
  session

### Secondary (MEDIUM confidence — WebSearch/WebFetch, cross-checked where possible)

- `contentauthenticity.org/blog/digital-watermarking-interoperable-durable-content-credentials` —
  durable credentials as C2PA's own answer to non-survival through transforms
- `c2pa.org/faqs`, `spec.c2pa.org` (specification existence confirmed; full text not fetched)
- `github.com/imageio/imageio-ffmpeg` — confirms ffmpeg-only bundling (no ffprobe)
- OpenAI's own moderation docs (`developers.openai.com/api/docs/guides/moderation`) — free tier,
  image support
- LAION-AI/aesthetic-predictor, christophschuhmann/improved-aesthetic-predictor — exist, open source,
  **not recommended** given the Haiku 4.5 consolidation argument above

### Tertiary (LOW confidence — noted, not relied upon)

- Various SEO-content-mill blog posts asserting "C2PA does not survive re-encoding" in absolute terms
  — directionally consistent with the primary/secondary sources above but not independently
  authoritative; the architectural recommendation (embed last) does not depend on the strong version
  of this claim being exactly true, only on it being a real risk worth designing around
- Third-party credit-cost blog posts for Higgsfield models (pre-existing `[F]` per SPIKE-001,
  reconfirmed excluded here — not repeated as data anywhere in this document)

## Metadata

**Confidence breakdown:**
- Standard stack (Higgsfield integration mechanics, credential lifecycle): HIGH — measured directly
  against the live account and filesystem this session, not inferred from docs
- QA gate architecture (Haiku 4.5 consolidation): HIGH on the architectural argument (CLAUDE.md's own
  model assignment is unambiguous), MEDIUM on specific prompt/rubric design (not yet built or tested)
- C2PA durability: MEDIUM — the risk and the mitigating pipeline order are well-supported, but the
  primary C2PA spec text on exact failure behavior was not directly fetchable this session (two
  WebFetch attempts on the official docs returned no usable content)
- Cost-ledger integration: MEDIUM — the mechanism (`generate cost` dry-run) is HIGH confidence
  (measured), but the credits-vs-USD representation is an open governance question, not a technical
  gap

**Research date:** 2026-09-02/03
**Valid until:** 14 days for the Higgsfield-specific findings (CLI version, model list, and pricing
are vendor-controlled and this session already found one internal inconsistency between a marketing
page and live behavior — re-verify `generate cost` and `model list` output if planning is delayed);
30 days for the QA-gate architecture and C2PA findings (slower-moving).
