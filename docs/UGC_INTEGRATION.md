# The UGC format family — what is built, and how to run it

Operator requests 2026-10-26: a new kind of video post — UGC-style (people playing,
reacting, competing, in social situations) — for every asset, generated from one shared,
research-backed template; gated on `template_id: ugc`; the system's own rules must not
block faces and people for this template; royalty-free beat samples (hook, transitions,
CTA) and music.

## The gate

An item is UGC when `content_attributes.template_id` is exactly `ugc`. Nothing else
changes behaviour. Every non-UGC post is built exactly as before.

Two ways the value lands:

| How | Where | Notes |
|---|---|---|
| Selection | `ugc.claim()`, called by the generation stage for a video item with an empty `template_id` | Each asset's `ugc_video` block: `enabled`, `share`, `formats`. Deterministic on item id. Skips items with no tactic (operator-scheduled items), which the art-directed lane could not direct. |
| By hand | `python -m ops.mark_ugc --asset <slug> --next N [--apply]` or `--items <ids>` | Dry run by default. Marks only planned/draft video items with a tactic, no variant yet, and an empty template. |

Shares shipped: Gin Rummy Super 0.25, Word Match 0.25, Blitzmate 0.25, E4 0.20,
ClickBid 0.15 (lower on purpose — trust-sensitive category). Stop selection for an asset
with `ugc_video.enabled: false`; hand-marked items stay UGC.

## What the system's rules do to a UGC post

### Lifted for `ugc` only

| Rule | Where it lived | What UGC gets instead |
|---|---|---|
| "NO FACES IN VIDEO", "recognition without a face", "body from the shoulders down" | Art Director system charter | `_UGC_DIRECTION_CHARTER`: faces allowed as the subject; explicit adult age 30+ in every shot prompt; realism rules for faces; no lip-synced speech (clips are silent); scenes, never testimony. Derived from the standing charter at import — every other rule is identical text in both, and drift raises. |
| Every video routed to the cut / motion / treated lanes | `generation_stage.run_generation_stage` | A UGC item skips those lanes (none can show a person) and goes to the art-directed lane. |
| Minor-word scan refusing `son`, `daughter`, … (so "her son-in-law" was refused) | `art_direction.refuse_minor_depiction` | In-laws and explicitly adult relatives ("her adult daughter, in her forties") pass. `kid`, `teen`, `boy`, `girl`, bare `daughter` etc. still refuse. |
| GRS off-limits "AI-generated faces presented as real players" read as "no generated faces" | Art Director prompt | A scope note: it forbids presenting a generated person as a real customer / identifiable individual, not a generated adult acting a scene. |
| No family-specific guidance | — | The family playbook is injected below the asset's own video playbook and above craft notes; the copywriter gets `ugc.COPY_NOTE` (checked clean against every asset's blocked terms). |

### Kept, deliberately

| Rule | Why it stays |
|---|---|
| Vision safety gate (minor / nsfw / gambling positioning) | Child safety and platform law; it already flags only someone *clearly* under 18, so cast adults pass. |
| Compliance word filters, `never_say`, gambling vocabulary | Platform ad policy and store ratings. |
| REQ-002 AI disclosure + C2PA | Law (NY GBL §396-b, EU AI Act Art. 50) and the only documented distribution penalty. |
| Real capture on every screen (magenta key) | The UK ASA has banned game ads for non-representative gameplay. |
| REQ-026 audio rights | A cross-posted business video cannot use library or trending tracks. |
| Spend cap and credit floor | Money. Each UGC video is 3–6 generated clips (~40–60 credits). |

The script-approval gate (`ops/brief_gate.GATED_LANES`) is empty by your earlier decision,
so UGC scripts render unattended. Put `"video"` back in that set to read every script first.

## Audio

1. **Music bed** — unchanged path: `generation/soundtrack.py` + `config/assets/music.yaml`
   (Mixkit Music Free License, mixed into the file because the publishing API cannot attach
   Instagram's catalogue to most formats).
2. **Beat effects (new, UGC only)** — `generation/sfx.py` + `config/assets/sfx.yaml`, files in
   `creatives/sfx/<cue>/` (25 Mixkit sounds, Sound Effects Free License). Mixed AFTER the
   music (the `music_only` brands drop a video's own audio, so effects mixed first would be
   lost), with the bed dipped `base_gain_db` under them and a limiter on the sum.
   - hook on the first frame · a transition under each cut before the payoff shot · payoff
     at the second-to-last shot · CTA at the last shot.
   - Per-brand palettes follow each playbook: no cut whooshes for the card games ("avoid
     sound effects on every cut"), quiet for E4, notification-shaped for ClickBid, energetic
     for Blitzmate. Nothing casino-coded (slot, coin, payout) is in the library.
   - Measured on a real 20 s render: every cue lands on its beat; peak −2.1 dB with music.

## Files

| File | Change |
|---|---|
| `generation/ugc.py` | **New.** The gate: selection, claim, copy note. |
| `generation/sfx.py`, `config/assets/sfx.yaml`, `creatives/sfx/` | **New.** Beat effects. |
| `ops/mark_ugc.py` | **New.** Force items into the family. |
| `generation/art_direction.py` | `ItemDirection.template_id`; UGC charter + `charter_for`; playbook injection; scope note; `mask_adult_relatives`. |
| `generation/guides.py` | `ugc_block` / `ugc_for`, `<<<UGC-FAMILY>>>` markers. |
| `orchestrator/stages/generation_stage.py` | Claimable items carry `template_id`, `tactic_id`; the gate before every lane; copy note. |
| `generation/pipeline.py` | `_with_sfx` after `_with_soundtrack`, before the gates. |
| `learning/creative_intel.py` | `ugc` reports as family `video:ugc`. |
| `config/assets/{ginrummysuper,word-match,blitzmate,e4-chess-trainer,clickbid}.yaml` | `ugc_video` block appended. |
| `config/assets/guides/_shared/ugc-video.md` | The family playbook (incl. what the automated lane can do, Part 13b brief mapping). |
| `research/ugc-virality-brief-2026-10.md` | Evidence and sources. |
| `tests/test_ugc_family.py`, `tests/test_sfx.py` | **New.** 59 tests. |
| `CLAUDE.md` | One paragraph recording the family and what is not lifted. |

## First run

1. Run the suite on Windows (it needs the test Supabase): `.venv\Scripts\python.exe -m pytest tests/test_ugc_family.py tests/test_sfx.py tests/test_art_direction.py tests/test_generation_stage.py`.
2. Restart the service so the new modules load.
3. Force one post and watch it: `.venv\Scripts\python.exe -m ops.mark_ugc --asset ginrummysuper --next 1 --apply`.
4. Read the first two or three UGC posts closely before trusting the share: faces (age read,
   artifacts), the screen key, the caption lines, the effects.

## Known limits

- **No lip-sync.** Generated clips are silent; characters react, they do not talk to camera.
  Dialogue is burned captions. Talking-head formats need a lip-sync/speech video model —
  a per-model credit decision on CLAUDE.md's ask-first list.
- **Voiceover** (`generation/voices.py`, TTS) exists but has no production call site; wiring
  it for UGC is a small follow-up.
- **Real creators (sources A/B)** have no pipeline; the playbook's review/diary scenarios are
  operator-run.
- Kling 3.0 Turbo is the decided video model; face quality on it is unmeasured.
