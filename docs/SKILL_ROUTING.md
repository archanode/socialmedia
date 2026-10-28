# Skill routing

Operator request 2026-10-06: integrate a set of third-party creative skills and
build a performance-learning "creative intel" layer. Decided the same day, after
a read-only survey of every repo (pins and audit: `vendor/LOCKFILE.md`):

- **Organic only for now.** No paid/UA pipeline exists. The Meta ads token and
  account id are in the secret store (`meta_ads_read_token`,
  `meta_ad_account_id`) for the UA phase. The token currently also carries
  `ads_management`; the policy is read-only regardless.
- **Distil, don't execute.** The unattended runtime loads no skills (REQ-010),
  and ~250k tokens of skill text per post would break CLAUDE.md's per-post
  cost rule. Each used skill is distilled into short, stats-free text that the
  existing prompts already read.
- **Humanizer as prompt rules**, with no extra model call per post.

## One primary owner per job

| Job | Primary | How it reaches the work |
|---|---|---|
| Strategy / calendar (organic) | Existing CMO -> SMM cascade + learning-loop bandit | `strategy/`; reads the learning playbook via `playbook_block` |
| What has worked | Learning loop (`learning/`), viewed through `learning/creative_intel.py` | Strategy: whole playbook region. Copywriter: only beliefs about the post's own attributes (`learning.playbook.attribute_beliefs_region`). People: `/creative-intel refresh` and `report` |
| Brand rules / voice | Operator playbooks (`config/assets/guides/<asset>/image.md`, `video.md`) + asset record (`voice`, `never_say`, compliance) | `guides.guide_block`, `compliance.py` |
| Voice checklist | brand-voice plugin's guideline METHOD, run once over the operator's own sources | `config/assets/guides/ginrummysuper/voice.md`, via `guides.craft_block` |
| Hooks, captions, CTAs, short-form scripting | vyral content-skills + marketingskills `social`, distilled | `config/assets/guides/_shared/craft.md` via `guides.craft_block` (copywriter + art director) |
| Human-sounding prose (all copy) | blader/humanizer, distilled to a checklist | section E of `craft.md` |
| Reels craft: hooks, editing, audio, on-screen text, story types (video posts) | Meta's "Reels ads Creative Playbook", distilled 2026-10-28 with every statistic and paid-only mechanic removed | `config/assets/guides/_shared/reels.md` via `guides.reels_block` (Art Director, video only); 8-word cap on `PostBrief.caption_lines`; beat SFX on every video lane (`sfx.yaml` `families: ["*"]`) |
| Carousels and story sets | Drawn template lane (`generation/grs_image_lane.py`, `grs_templates.py`) | Rotation and carousels (Instagram) |
| Templated reels | `grs_video_builder.py` (ffmpeg), through `generation/grs_cut.py` | The video cut lane |
| Generated imagery / video | Higgsfield (existing vendor lane) | Art-directed lane |
| Final checks | QA gates, sandbox panel, compliance filter, C2PA, publish guard | Unchanged |
| Approval / publish | Existing outbox + Zernio | Unchanged |

## Authority order inside a prompt

1. Compliance record and safety rules: refusals, never preferences.
2. The operator playbook (`<<<PLAYBOOK>>>`).
3. Craft notes + voice checklist (`<<<CRAFT>>>`): lower authority, no numbers.
4. Learning-loop beliefs: labelled hypotheses, never stated as fact.

## Not integrated, and why

| Repo | Status | Reason |
|---|---|---|
| Hainrixz/open-carrusel | rejected | Next.js/React app with puppeteer Chromium that spawns `claude -p` with unrestricted Bash (REQ-010; Brief §B4 rejects frontend frameworks). Duplicates the drawn carousel lane. |
| remotion-dev/skills | rejected for now | React/Remotion (Brief §B4), npx at run time, remote meme SFX with rights risk, no license file. `grs_video_builder` covers templated reels. |
| charlesdove977/carousel-builder | deferred | Needs a Canva MCP account and contains a Higgsfield referral link; the drawn lane covers carousels. |
| marketingskills `ad-creative`, motion-team/creative-strategy-skills | deferred to the UA phase | No paid pipeline yet. Vendor promotions are stripped when distilled. |

## Tags

The creative ID is `content_items.uuid`, which is also Singular's `pcrid`. The
requested tags map to existing columns where they can:

- hook_mechanism -> `hook_type`
- pillar -> `topic_cluster`
- length -> `length_bucket`
- format -> `format`
- visual_style -> `template_id` (template family)
- story type (Meta's Reels playbook) -> `story_type` (migration 038, video only;
  values in `config/story_types.py`, craft in reels.md G). Scored only where the
  art-directed lane built it: the cut, motion and treated lanes reset it to
  `unspecified`, because they never see it.

`mode`, `awareness_stage` and `persona` need a migration and widen the
learning loop's experiment design. They are deferred to the UA phase, where
they matter.
