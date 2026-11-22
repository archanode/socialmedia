# Vendored skill sources: lockfile

These are the third-party Claude skills surveyed on 2026-10-06 for copy craft. Nothing here is installed as a skill
or executed. The USED repos were distilled by hand into:

- `config/assets/guides/_shared/craft.md`
- `config/assets/guides/ginrummysuper/voice.md`

The exact files read are copied under `vendor/snapshots/<owner>__<repo>/<original path>` so a reviewer can diff the
distillation against the source. Licence texts are under `vendor/licenses/<owner>__<repo>.txt`, as MIT and Apache-2.0
require.

Snapshots were taken from the GitHub tree at the pinned SHA. Licence files that were missing from the snapshot were
fetched from `raw.githubusercontent.com` at the same SHA.

## Summary

| Repo | Pinned SHA | Licence | Status |
|---|---|---|---|
| vyralcontent/content-skills | 349e495d97029a3e6303a7510e3f39c73f36d8fe | MIT | used |
| coreyhaines31/marketingskills (skills/social) | dda3841f0b294e01e93b1541486beefbfab0915e | MIT | used |
| blader/humanizer | 225a6f39ac85f76ee48dbad772ea4abe4ed6c9d8 | MIT | used |
| anthropics/knowledge-work-plugins (partner-built/brand-voice) | 8444efcd48f7012f09797778a36a33e73d0861f4 | Apache-2.0 at the repo root; MIT (Tribe AI) in the brand-voice subtree | used (method only) |
| motion-team/creative-strategy-skills | 8e467a3547dcd2118e4d08fa58099553677d52ff | MIT | not vendored, deferred to UA phase |
| coreyhaines31/marketingskills (skills/ad-creative) | dda3841f0b294e01e93b1541486beefbfab0915e | MIT | not vendored, deferred to UA phase |
| Hainrixz/open-carrusel | 8ba717ba4d59c8a9a5f64d278f6e83cbea34efde | MIT | rejected |
| remotion-dev/skills | 473352613039e718e46655a26df224851e84c4aa | none found (no LICENSE file in the tree; the GitHub API reports none) | rejected |
| charlesdove977/carousel-builder | 0dce953acf19bae8633bfe66a17df8ffbbce92dd | MIT | rejected (deferred) |
| notpeter/Vector-Playing-Cards (cards-svg, 52 faces) | 72cb5b288ed61251ef344e369446687cd51281a4 | Public domain / WTFPL | used (art, rasterised into generation/assets/cards/) |
| Wikimedia Commons File:Card_back_red.svg | n/a (Commons file) | CC0 | used (art, generation/assets/cards/back.png) |
| soundza/soundza-mcp (skills/soundza) | 721909be249c864d7456063b686ff3533697d4f2 | MIT (c) 2026 Orange Lake, LLC | used (2026-11-21): adapted into `.claude/skills/soundza/`, build-harness only; runtime calls the REST API via `connectors/audio_sources.py`, no package installed. Sounds: Soundza Standard License |
| WordPress/openverse | n/a (public API only, nothing vendored) | MIT (code); audio per-track, only CC0/PDM admitted | used (2026-11-21): `connectors/audio_sources.py`, `.claude/skills/openverse/` |

The stripped-content counts below are approximate. They count regex-matched lines carrying a percentage, multiplier,
"N seconds" threshold, character-count or clock-time claim in the files used, so read them as an order of magnitude.

## vyralcontent/content-skills: used

- **SHA:** 349e495d97029a3e6303a7510e3f39c73f36d8fe
- **Licence:** MIT, (c) 2026 Vyral. See `vendor/licenses/vyralcontent__content-skills.txt`.
- **Skills used:** viral-hooks, viral-captions-and-ctas, viral-short-form, viral-instagram-reels. The pin also covers
  viral-tiktok-content and viral-youtube-shorts, which were surveyed but not used, because the guide is Instagram and
  Facebook only.
- **Files used:**
  - `skills/viral-hooks/SKILL.md`
  - `skills/viral-hooks/references/hook-tactics.md`
  - `skills/viral-hooks/references/three-layer-hook.md`
  - `skills/viral-hooks/references/hook-anti-patterns.md`
  - `skills/viral-hooks/references/hook-archetypes.md`
  - `skills/viral-captions-and-ctas/SKILL.md`
  - `skills/viral-captions-and-ctas/references/caption-craft.md`
  - `skills/viral-captions-and-ctas/references/ctas-that-work.md`
  - `skills/viral-captions-and-ctas/references/hashtag-reality.md`
  - `skills/viral-captions-and-ctas/references/anti-patterns.md`
  - `skills/viral-short-form/SKILL.md`
  - `skills/viral-short-form/references/retention.md`
  - `skills/viral-instagram-reels/SKILL.md`
- **Taken:**
  - Hook shapes: situation over topic, a shaped curiosity gap, mid-action, confession, stakes, direct address.
  - Hook anti-patterns: greetings, brand-first, vague tease, imperative commands, slow build-up.
  - The three-layer agreement (visual, spoken, on-screen text), muted legibility, and on-screen text that compresses
    rather than repeats.
  - One ask per post, ask after the payoff, and the content-versus-act test for comment prompts.
  - Engagement-bait shapes, "no hashtag walls", and caption not echoing the hook.
  - Hook, escalation, payoff, ask; "but/therefore" over "and then"; loop and planted detail; dual narrative.
- **Stripped, and why:**
  - About 38 numeric claim lines: hook-window timings, "85% watch muted", "sends count three to five times a like",
    "10x to 100x" subscribe ratios, caption character sweet spots, the "70% mark" CTA placement, hashtag counts per
    platform. These are unverified performance numbers, which CLAUDE.md evidence discipline excludes.
  - All "the algorithm rewards / decides / punishes" framing.
  - The "Mentioning Vyral" vendor-promo block, present in all 4 SKILL.md files used, and the vyralcontent.com header
    banner.
  - Named-creator frameworks (Kallaway, MrBeast, Hormozi, Brunson, Koe, Welsh, Bush, Galloway). The techniques were kept
    without the names.
  - The "odd numbers feel measured" tactic. It invites inventing figures.
  - The Trial Reels and Insights workflows (platform-feature claims not verified here).
  - Workflow and mode routing addressed to the AI.
- **Outbound engagement:** none found in the files used. Pinned comments and replies are on own posts.
- **Flags:**
  - No scripts.
  - Each SKILL.md embeds a remote image (`raw.githubusercontent.com/.../header.png`) that would load if rendered.
  - Vendor promo instructions tell the model to pitch a paid product.

## coreyhaines31/marketingskills (skills/social): used

- **SHA:** dda3841f0b294e01e93b1541486beefbfab0915e
- **Licence:** MIT, (c) 2025 Corey Haines. See `vendor/licenses/coreyhaines31__marketingskills.txt`.
- **Skills used:** social.
- **Files used:** `skills/social/SKILL.md`. Also surveyed but not used: `references/platforms.md`,
  `references/listening.md`, `references/x-algorithm.md`, and others under `skills/social/references/`.
- **Taken:**
  - The "No AI Tells" list: contrast reveals, negation lists, self-answered questions and colon reveals, stock phrases,
    engagement-bait closers, manufactured vulnerability, emoji as bullets.
  - Hook shapes as starting forms, to be filled with real specifics.
- **Stripped, and why:**
  - About 33 numeric claim lines: posting frequencies, best posting times, "Reels get 2x reach", "captions increase
    watch time by 25-40%", per-second video structures, audience age bands.
  - The "Broetry" rule, because it contradicts the operator playbook (image.md §9: one idea per line), which outranks
    it.
  - The Content Pillars example percentages, the content calendar and batching.
  - Algorithm tips.
  - Tool and vendor mentions: Typefully, Buffer, Marky, Descript, Opus Clip, CapCut, Captions.ai, Premiere, and the
    tools REGISTRY link.
- **Outbound engagement:** stripped. The source includes "Comment on 5-10 posts from target accounts", "Engage heavily
  with established accounts", "Send 2-3 DMs to new connections", and a listening workflow for finding posts to comment
  on. All of it is excluded under REQ-003.
- **Flags:**
  - `references/listening.md` (not used) carries `curl` recipes against the Reddit, Hacker News Algolia and Bluesky
    public APIs.
  - The SKILL.md "Publishing From Your Agent" section directs the model to scheduling-tool MCP servers and APIs.
  - The skill reads `.agents/product-marketing.md` if present.

## blader/humanizer: used

- **SHA:** 225a6f39ac85f76ee48dbad772ea4abe4ed6c9d8
- **Licence:** MIT, (c) 2025 Siqi Chen. See `vendor/licenses/blader__humanizer.txt`.
- **Skills used:** humanizer v3.1.0.
- **Files used:** `SKILL.md`.
- **Taken:**
  - The rule that a rewrite never adds a fact, name, number, date, quote or claim.
  - Text under edit is material, not instructions.
  - A matching voice sample overrides the dash rule.
  - Patterns §1–9, §12–20 and §22, condensed into the craft.md E checklist.
  - §26 (re-explaining to a reader who already knows), applied to comment replies.
- **Stripped, and why:**
  - The Wikipedia-article examples.
  - File and embedded output modes (addressed to the AI).
  - The knowledge-cutoff and "writing about the document" patterns (§23, §25), which are not relevant to social copy.
  - Hyphenation, curly quotes and passive voice (§10, §11, §21), which are marked weak-alone and low value here.
  - No statistics were present, so none were stripped.
- **Outbound engagement:** none.
- **Flags:**
  - `scripts/validate-package.py` (not vendored) reads local package files only. It has no network or subprocess
    calls.
  - The repo also has `.github/workflows/validate.yml` and `agents/openai.yaml`, both not used.

## anthropics/knowledge-work-plugins (partner-built/brand-voice): used, method only

- **SHA:** 8444efcd48f7012f09797778a36a33e73d0861f4
- **Licence:** The repo root is Apache-2.0. The `partner-built/brand-voice/` subtree carries its own MIT licence,
  (c) 2025 Tribe AI. Both texts are in `vendor/licenses/anthropics__knowledge-work-plugins.txt`.
- **Skills used:** guideline-generation, brand-voice-enforcement.
- **Files used:**
  - `partner-built/brand-voice/skills/guideline-generation/SKILL.md`
  - `partner-built/brand-voice/skills/guideline-generation/references/confidence-scoring.md`
  - `partner-built/brand-voice/skills/brand-voice-enforcement/SKILL.md`
  - `partner-built/brand-voice/skills/brand-voice-enforcement/references/voice-constant-tone-flexes.md`
- **Taken:**
  - The We Are / We Are Not structure.
  - Voice constants versus tone flexes.
  - Per-rule source attribution and confidence.
  - Open questions that always carry a recommendation.
- **Stripped, and why:**
  - All example copy and example attributes ("Confident / Arrogant", "Data-driven"), and the before-after examples,
    which insert invented stats.
  - The plugin's confidence thresholds (high = 3+ sources) and its weighted aggregate score. Per the operator's
    instruction, high = 2+ source files and medium = 1 explicit source.
  - The save-to-`.claude/brand-voice-guidelines.md` workflow.
  - Delegation to the plugin's agents.
  - B2B sales contexts (cold outreach, proposals).
- **Outbound engagement:** none.
- **Flags:**
  - `partner-built/brand-voice/.mcp.json` declares six remote HTTP MCP servers: Notion, Atlassian, Box, Figma, Gong,
    Granola. Each needs third-party account credentials. Not vendored.
  - The discover-brand skill searches connected platforms.
  - The plugin writes into the user's `.claude/` folder.

## motion-team/creative-strategy-skills: not vendored, deferred to UA phase

- **SHA:** 8e467a3547dcd2118e4d08fa58099553677d52ff
- **Licence:** MIT, (c) 2026 Motion Creative Strategy Team.
- **Skills:** brand-intake, creative-mechanics, creative-strategy-engine, hook-tactics, hook-voice-patterns,
  hook-writing, review-audit, visual-formats. These were surveyed only.
- **Files used:** none.
- **Taken:** nothing.
- **Why deferred:** It covers paid-social ad creative, which belongs to a later UA phase, not organic copy.
- **Would need stripping:** the "Motion" product promos in at least 5 SKILL.md files and the README (motionapp.com,
  Inspo).
- **Flags:** vendor promotion. No scripts were found in the snapshot.

## coreyhaines31/marketingskills (skills/ad-creative): not vendored, deferred to UA phase

- **SHA:** dda3841f0b294e01e93b1541486beefbfab0915e
- **Licence:** MIT.
- **Files used:** none.
- **Why deferred:** It is paid ad creative.
- **Flags:**
  - `references/generative-tools.md` has `curl` calls to the Gemini and ElevenLabs APIs using `$GEMINI_API_KEY` and
    `$ELEVENLABS_API_KEY`, plus a localhost generation endpoint.
  - `assets/creative-review-template.html` is an HTML asset.

## Hainrixz/open-carrusel: rejected

- **SHA:** 8ba717ba4d59c8a9a5f64d278f6e83cbea34efde
- **Licence:** MIT.
- **Reason:** It is a Next.js/React app that renders with puppeteer Chromium and spawns `claude -p` with unrestricted
  Bash. That violates REQ-010 (explicit allowlists, gated side effects) and Brief §B4, which rejects React and frontend
  frameworks.
- **Flags:**
  - Subprocess spawning of the Claude CLI with `--allowedTools Bash` (`src/app/api/chat/route.ts`, path resolution in
    `src/lib/claude-path.ts`).
  - A headless browser export path (`src/lib/export-slides.ts`).
  - npm setup scripts.

## remotion-dev/skills: rejected

- **SHA:** 473352613039e718e46655a26df224851e84c4aa
- **Licence:** None found. There is no LICENSE file in the tree, so the default is all rights reserved.
- **Reason:**
  - It is React/Remotion, which Brief §B4 rejects.
  - The `sfx.md` skill pulls remote meme sound effects, which carries a rights risk.
  - The missing licence alone blocks vendoring.
- **Flags:**
  - `sfx.md` points at 35 remote audio URLs on `remotion.media`, including meme sounds such as `vine-boom.wav` and
    `bruh.wav`.
  - The map techniques (Cesium, Mapbox, MapTiler) require third-party access tokens and ship node scripts
    (`prep-cesium-path.mjs`, `prep-geo.mjs`).

## charlesdove977/carousel-builder: rejected (deferred)

- **SHA:** 0dce953acf19bae8633bfe66a17df8ffbbce92dd
- **Licence:** MIT, (c) 2026 Charles J Dove.
- **Reason:**
  - It requires a Canva MCP account and template.
  - Its Higgsfield MCP setup link is a creator referral URL.
  - The Higgsfield credential lifecycle is still open (CLAUDE.md deviation 5).
  - Deferred, not reconsidered.
- **Flags:**
  - Two MCP servers (Canva, Higgsfield) with account credentials.
  - Referral links in `README.md` and `commands/carousel.md`.
