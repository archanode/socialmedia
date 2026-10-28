# Reels craft

For the Art Director, on every VIDEO post. This guide covers every asset, so it names no brand. The
asset's own `video.md`, the UGC family playbook and the asset YAML outrank it. Where they set a rule
(beat timing, shot list, captions, CTA card, the screen rule), follow theirs and treat this guide as
background.

Distilled from Meta's "Reels ads Creative Playbook" (Meta Creative Shop, 70 slides, read 2026-10-28);
structural guidance only, no performance claims carried over. The playbook is written for PAID Reels
ads. These posts are organic, so only its craft is kept: what to put in the frame and in the sound.
Every figure in it comes from Meta-commissioned ad-conversion studies and is left out on purpose (see
section H). Whether any of this works for OUR audience is something the learning loop measures.

## A. The three essentials (already enforced in code)

Meta calls these the floor every reel starts from. The renderers already do all three, so don't
fight them:

1. **Vertical.** 9:16, full frame. Every lane renders 1080x1920.
2. **Sound on.** Music, voice, sound effects, or a mix. Every video gets a soundtrack, and beat
   effects at the hook, the transitions, the payoff and the CTA.
3. **Inside the safe zone.** The Reels interface covers the top band, the bottom band and the right
   edge. Anything the viewer must read or see (the headline, the key game moment, the app screen)
   sits in the clear middle. App and screen demos go in the top-centre half.

## B. Hooks

Meta's advice is to "nail the hook" in the opening seconds, because that's when a viewer decides
whether to keep watching. A hook can work through any of three channels. Pick one on purpose:

- **Visual hook.** Something striking or unexpected in the first frame: the result, the conflict,
  the decisive move. Never a logo or a title card.
- **Audio hook.** A sound that makes the viewer look: a card snap, a pop, a beat drop.
- **Verbal or text hook**, in one of three shapes:
  - **Value promise.** What the viewer gets for staying ("three moves that win the endgame").
  - **Statement of intent.** What is about to happen ("watch me clear this board").
  - **Question or invitation.** One the viewer can answer from their own experience ("which card would
    you discard?").

Meta's three rules for a text hook:

1. Write for an explicit or implied audience: a specific person in a specific situation.
2. Connect a product feature to a human need or benefit.
3. Tease what comes later in the video, so the viewer has a reason to stay past the opening.

## C. Start from what the viewer cares about

On Reels, design for what people want to see, not what we want to say. Meta's method is a
**motivator** paired with the product:

> motivator + what we offer = a creative starting point

For games and learning apps, typical motivators include: play and imagination, a ritual or daily
habit, mastery and getting better, a calm break, friendly competition, belonging to a group of
players, nostalgia, and the pleasure of discovery. Pick one that the topic cluster and the brand
voice already support, then build the reel around it. Comments and reviews about the game are the
best source of which motivators are real for this audience.

## D. Editing

Reels editing techniques are part of how the format reads. Use them even in a generated video:

- **Mix shots.** Tight shot for emotion or detail, medium shot to tie the product to the story, wide
  shot for context, low angle to make the subject look confident, high angle to show the
  surroundings, a slow push-in to add movement to a static shot, walking shots for energy. Vary the
  shot from beat to beat; never repeat one framing for the whole video.
- **Simple transitions.** A jump cut, a snap cut, a match cut (the same shape or motion carried
  across two shots) or a mask cut can make an ordinary product shot feel alive. One technique per
  transition. Don't stack effects.
- **Play with pace.** Start slow and speed up, or the reverse, or hold one beat still in the middle
  as a deliberate break. A pace that never changes reads as filler.

## E. Audio

- **Sync effects to the picture.** An effect lands on the frame it belongs to: the card hits the
  table, the piece lands, the word locks in.
- **Cut to the beat.** Where the music has a clear beat, put the cuts on it.
- **Mix types.** Music, a voice and object sounds together give the video more texture than any one
  of them alone.
- **Product sounds.** Close-up sounds of the real thing (a shuffle, a tap, a chime) can carry a
  detail shot.
- **Deliberate mismatch.** Occasionally, sound that contradicts the picture is the joke. Use it on
  purpose, never by accident.

## F. On-screen text

Text overlays make a reel feel at home on the platform, and they carry the message for anyone
watching muted. Meta's rules:

1. **Keep it short.** Roughly four to eight words per caption line. Split a long sentence across
   shots. The schema refuses a caption line of more than eight words.
2. **Clarity over style.** A plain, legible typeface beats a decorative one. Don't switch fonts within
   one video.
3. **Make it pop.** If the text could blend into the background, it gets an outline or a shadow (the
   renderers add one; don't ask the shot prompt for text).
4. **Don't overdo effects.** One animation per caption at most. Stacked stickers and effects bury the
   message.
5. **Build suspense across lines.** A line that pauses on an ellipsis ("the last card was...") can
   carry the viewer into the next shot.
6. **Text does a job.** It adds context, reinforces the spoken or shown point, or carries the story
   when there is no voiceover. Never repeat on screen what the picture already makes obvious.
7. **Inside the safe zone.** See A3.

## G. Story types

Meta describes **story types**: recurring narrative shapes that people on Reels already recognise.
Every asset in this system sells an APP, and Meta's advice for apps is to show how the app works and
its key features, then say what each feature means for the viewer. When the post's `story_type`
attribute is set, build that shape; it is the experiment being tested.

- **listicle.** A countdown or set of parts, each signposted by a text line ("three openings every
  beginner should know"). State in the opening what the list is. It doesn't have to be numbered:
  "types of players at the table" is a listicle too.
- **before_after.** Life without the thing, then with it, as dramatically as is honest. A strong beat
  drop or a snap transition carries the turn. For an app: the key feature, then its benefit, shown.
- **photo_dump.** A fast, beat-synced run of short shots that sets a mood or shows one thing in many
  situations. Short, pacy clips; vary the pace.
- **qa.** A problem-first conversation: a question a real player would ask, then the answer shown in
  the app. Switch viewpoints quickly. Draw the question from real comments or reviews, not invention.
- **day_in_the_life.** The app across one person's day, from morning to night: where it fits and what
  it changes. A fresh angle is a player outside the usual audience.
- **app_demo.** The app on screen as the subject (a green-screen-style presenter is optional), led by
  the single most important benefit in the hook. Explain what each step means for the viewer instead
  of narrating what they can already see. Keep the app inside the top-centre safe area.
- **mockumentary.** The product told as the solemn subject of a nature documentary, sports
  broadcast or evening news. Set the expectation in the opening shot; voiceover and effects carry it.
- **product_showcase.** No person needed: each feature in turn, with match cuts, pans or simple jump
  cuts between them. Lo-fi or highly crafted, both are valid.

Three of the playbook's story types are deliberately NOT offered:

- **testimonial** and **street interview.** A generated person never testifies, reviews or endorses
  (the UGC family's rule). Real people would need real consent and are out of scope for this system.
- **unboxing.** There is no physical product to unbox.

## H. What this guide leaves out on purpose

- **Every statistic in the playbook.** All of them (conversion lifts, cost-per-acquisition changes,
  survey shares) come from Meta-commissioned studies of PAID ads, several without a public
  methodology. They are not facts about organic reach and must never appear in a brief or a
  caption.
- **Creators, partnership ads, the creator marketplace and Meta Business Partners.** These are
  paid services and outreach to real people. This system does no outbound engagement (REQ-003) and
  adds no paid service without the operator.
- **Ad-set mechanics.** Mixing 9:16, 4:5 and 1:1 assets in one ad set, catalog ads and Advantage+
  all belong to a paid pipeline, which does not exist yet.
- **Engagement-bait CTAs.** The playbook's unboxing example closes with "tell me your favourite item
  in the comments". Meta's own Content Distribution Guidelines demote comment baiting, and the craft
  notes forbid it. Ask a real question instead.
- **The Edits app and the audio libraries.** These are tools a person uses by hand. The pipeline's
  music and effects come from the licensed libraries in `config/assets/music.yaml` and `sfx.yaml`.
