"""
The image-template rotation: WHICH template each image post uses, and building it.

OPERATOR, 2026-10-06: "you constantly do the same concept of an image post ...
i want you to build a strategy and tactics for 6 different image post templates
... and alternate between different image posts", then "add to the templates
carousels, tag posts as well". The strategy itself -- templates, weekly
targets, content banks -- lives in the asset record under `image_templates`;
this module is the rotation that reads it and the builder that turns one
choice into slides.

BUILT FOR GIN RUMMY SUPER, NOW ANY ASSET (operator, same day): "same template
concepts we made for gin rummy super ... i want for word match" and "for
clickbid i want now a collection of templates for image posts/carousels,
questions and many different types of posts". The name stays (the stage
imports it by this name and another engineer owns that file); nothing in the
rotation is Gin Rummy Super's any more. What differs per asset is in its
record: the templates it uses (`targets_per_week`), its banks, and its LOOK
(`theme`, `motif`, `kickers`, `footnote` -- see `grs_templates.Look`).
Templates that only make sense for one product register for that asset alone
(`REGISTRY[...].assets`): the computed gin hand needs gin rules, the word puzzle
needs a letter set.

WHY A RULE AND NOT A MODEL. The calendar decides THAT an image goes out on a
day and in which format; a prompt deciding which template it is would drift
back to whatever it last did, which is how every post became a phone in a
hand. The rotation is a deterministic function of what this asset has already
used: furthest below its weekly target goes next, never the same template twice
in a row. The choice is written to `content_attributes.template_id` BEFORE
anything renders (the attributes-before-publish rule), as
`tpl:<template>:<bank key>`, so the learning loop can measure each template and
each bank entry as an attribute of its own.

WHAT IS DRAWN AND WHAT IS NOT. Every template here is drawn by
`generation.grs_templates` from the brand kit (no model, no credits) except
those an asset lists under `vendor_templates` (GRS's `phone_in_hand`), which
stay on the vendor lane, capped by their target. Carousels take only FEED slots
and publish to Instagram only.
"""

from __future__ import annotations

import dataclasses
import functools
import datetime as dt
import pathlib
import subprocess
from typing import Any, Callable

from generation import compliance
from ops.child_env import ffmpeg_env

REPO = pathlib.Path(__file__).resolve().parent.parent
PREFIX = "tpl"
HISTORY_DAYS = 14
TERMINAL_UNUSED = ("cancelled", "declined", "discarded")

#: The region each template HASHES for the duplicate gate, on the 1080x1350
#: render, at `qa_gates.PHASH_TEMPLATE_HASH_SIZE`. A drawn template is the same
#: layout every time; hashing the whole frame measures the layout and refuses
#: distinct posts as duplicates (13 of 780 puzzle pairs at 256 bits, measured
#: 2026-10-06), while the region that CHANGES separates them (0 of 780, closest
#: 6, a re-encode 2). `tests/test_*_image_lane.py` measure every bank entry.
#: `word_puzzle`'s region is the card's own tile band (`puzzle_card.tile_band`),
#: which moves with the layout rather than being a box written out here.
PHASH_REGION: dict[str, tuple[int, int, int, int]] = {
    "hand_puzzle": (60, 420, 1020, 1120),
    "puzzle_carousel": (60, 420, 1020, 1120),
}
TEXT_REGION = (0, 0, 1080, 1150)

#: Templates whose bank key is the content item id: a new puzzle per item.
SEEDED = frozenset({"hand_puzzle", "puzzle_carousel", "word_puzzle", "word_puzzle_carousel", "longest_word",
                    "chess_puzzle", "chess_puzzle_carousel", "e4_puzzle", "e4_puzzle_carousel",
                    "chess_tactic", "chess_tactic_carousel"})


@dataclasses.dataclass(frozen=True)
class Built:
    template: str
    key: str
    slides: tuple[pathlib.Path, ...]
    phash_stills: tuple[pathlib.Path, ...]   # one per slide
    describe: str                            # what the post shows, for the copywriter
    extra: dict[str, Any]

    @property
    def carousel(self) -> bool:
        return len(self.slides) > 1


def config(asset_slug: str) -> dict[str, Any] | None:
    try:
        block = compliance.load_asset_record(asset_slug).get("image_templates")
    except Exception:  # noqa: BLE001 -- no record, no lane
        return None
    return block if isinstance(block, dict) else None


def handles(asset_slug: str, kind: str) -> bool:
    return kind == "image" and config(asset_slug) is not None


def template_id(template: str, key: str) -> str:
    return f"{PREFIX}:{template}:{key}"


def parse_template_id(value: str | None) -> tuple[str, str] | None:
    parts = str(value or "").split(":", 2)
    if len(parts) == 3 and parts[0] == PREFIX:
        return parts[1], parts[2]
    return None


def copy_rules(asset_slug: str) -> str | None:
    """
    The asset's own caption rules for template posts, or None (GRS: the stage's).

    `orchestrator/stages/generation_stage.TEMPLATE_COPY_RULES` was written for
    Gin Rummy Super (her persona, its card emoji). Until the stage reads this,
    `build` puts the same text at the top of `describe`, so a Word Match or
    ClickBid caption is told its own voice first.
    """
    value = (config(asset_slug) or {}).get("copy_rules")
    return " ".join(str(value).split()) if value else None


#: template -> the bank (list in the asset record) its keys come from.
_BANK = {
    "rule_card": "rule_cards",
    "two_option": "two_option",
    "this_or_that": "this_or_that",
    "nemesis": "nemesis",
    "who_taught": "who_taught",
    "room_ladder": "room_ladder",
    "moment": "moments",
    "minigame": "minigames",
    "teach_carousel": "teach_carousels",
    "word_duel": "word_duels",
    "which_game": "which_game",
    "straight_answer": "straight_answers",
    "step_card": "step_cards",
    "no_app": "no_app",
    "wallet_spotlight": "wallet_spotlight",
    "product_screen": "product_screens",
    "how_it_works": "how_it_works",
    "faq_carousel": "faq_carousels",
    "player_types": "player_types",
    "red_flags": "red_flags",
    "hot_take": "hot_takes",
    "finish_line": "finish_lines",
    "expect_reality": "expect_reality",
    "cross_promo": "cross_promos",
}


def _bank(cfg: dict[str, Any], template: str) -> list[dict[str, Any]]:
    return list(cfg.get(_BANK.get(template, ""), None) or [])


def _history(conn: Any, asset_id: int, item_id: int, since: dt.datetime) -> list[tuple[str, str, dt.datetime]]:
    rows = conn.execute(
        """
        SELECT ca.template_id, COALESCE(ci.planned_for, ci.created_at) AS at
          FROM content_items ci
          JOIN content_attributes ca ON ca.content_item_id = ci.id
         WHERE ci.asset_id = %s AND ci.id <> %s
           AND ca.template_id LIKE %s
           AND ci.status <> ALL(%s)
           AND COALESCE(ci.planned_for, ci.created_at) >= %s
         ORDER BY at, ci.id
        """,
        (asset_id, item_id, f"{PREFIX}:%", list(TERMINAL_UNUSED), since),
    ).fetchall()
    out = []
    for tid, at in rows:
        parsed = parse_template_id(tid)
        if parsed:
            out.append((parsed[0], parsed[1], at))
    return out


def choose(
    conn: Any,
    *,
    asset_slug: str,
    asset_id: int,
    item_id: int,
    content_format: str | None,
    planned_for: dt.datetime | None,
) -> tuple[str, str]:
    """(template, bank key) for this item. Deterministic in the DB's history."""
    cfg = config(asset_slug) or {}
    targets: dict[str, float] = {k: float(v) for k, v in (cfg.get("targets_per_week") or {}).items()}
    carousels = set(cfg.get("carousels") or ())
    vendor = set(cfg.get("vendor_templates") or ())
    fmt = str(content_format or "single_image").lower()
    ref = planned_for or dt.datetime.now(dt.timezone.utc)
    history = _history(conn, asset_id, item_id, ref - dt.timedelta(days=60))
    recent = [h for h in history if h[2] >= ref - dt.timedelta(days=HISTORY_DAYS) and h[2] <= ref]
    before = [h for h in history if h[2] <= ref]
    last = before[-1][0] if before else None

    from agents.hypotheses import PLATFORM_FORMATS

    # A carousel can only be chosen once something can PUBLISH one: the
    # Instagram catalogue entry is what routes it (`ops.publish_tick`).
    carousel_routable = "carousel" in PLATFORM_FORMATS.get("instagram", {})
    eligible = []
    for template, target in targets.items():
        if target <= 0 or template == last:
            continue
        if template in carousels and (fmt != "single_image" or not carousel_routable):
            continue    # carousels are feed posts; Stories take single templates
        if template not in vendor and not registered(template, asset_slug):
            continue    # a template this asset cannot draw is never chosen
        if template in _BANK and not _bank(cfg, template):
            continue
        eligible.append(template)
    if not eligible:
        raise ValueError(f"no eligible image template for {asset_slug} ({fmt})")

    def last_used(t: str) -> dt.datetime:
        times = [h[2] for h in before if h[0] == t]
        return times[-1] if times else dt.datetime.min.replace(tzinfo=dt.timezone.utc)

    def deficit(t: str) -> float:
        used = sum(1 for h in recent if h[0] == t)
        return targets[t] * HISTORY_DAYS / 7 - used

    template = sorted(eligible, key=lambda t: (-deficit(t), last_used(t), t))[0]

    if template in SEEDED:
        return template, str(item_id)          # the seed: a new puzzle per item
    if template in vendor:
        return template, "vendor"
    if template == "minigame_carousel":
        return template, "tour"
    return template, pick_key(_bank(cfg, template), template, history)


def pick_key(bank: list[dict[str, Any]], template: str, history: list[tuple[str, str, dt.datetime]]) -> str:
    """The bank entry used least (then longest ago, then first listed)."""
    uses = {e["key"]: 0 for e in bank}
    seen: dict[str, dt.datetime] = {}
    for t, k, at in history:
        if t == template and k in uses:
            uses[k] += 1
            seen[k] = at
    floor = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    return sorted(bank, key=lambda e: (uses[e["key"]], seen.get(e["key"], floor), bank.index(e)))[0]["key"]


# --------------------------------------------------------------------------- media


def _entry(cfg: dict[str, Any], template: str, key: str) -> dict[str, Any]:
    for e in _bank(cfg, template):
        if e["key"] == key:
            return e
    raise KeyError(f"{template} has no bank entry {key!r}")


def _frame(asset_slug: str, file: str, t: float, out: pathlib.Path) -> pathlib.Path:
    """One frame from a REVIEWED recording window; refuses anything outside one."""
    from generation.gameplay import gameplay_config
    from ops.install_ffmpeg import FFMPEG

    gp = gameplay_config(asset_slug)
    if gp is None or not any(s.file == file and s.start <= t <= s.end for s in gp.video_segments):
        raise ValueError(f"{file} at {t}s is not inside a reviewed gameplay window")
    subprocess.run(
        [str(FFMPEG), "-v", "error", "-y", "-ss", f"{t}", "-i", str(gp.directory / "video" / file),
         "-frames:v", "1", str(out)],
        check=True, capture_output=True, timeout=120,
        env=ffmpeg_env(),
    )
    return out


def _screen(asset_slug: str, name: str) -> pathlib.Path:
    """
    One screenshot the asset's creative manifest LISTS and does not refuse.

    The manifest (`config/assets/creatives/<slug>.yaml`) is the review: every
    entry was opened and described, and refusals carry their reason. A file
    that is only in the folder has not been looked at, so it is refused here
    too. The lane may refuse MORE than the manifest (`screen_refusals`, e.g.
    ClickBid's screenshots that carry earnings figures), never less.
    """
    from generation.gameplay import manifest_for, rejected_files

    cfg = config(asset_slug) or {}
    if name in rejected_files(asset_slug) or name in set(cfg.get("screen_refusals") or ()):
        raise ValueError(f"{name} is a refused screenshot for {asset_slug}")
    for c in manifest_for(asset_slug):
        if c.path.as_posix().endswith("/" + name) or c.path.name == name:
            if not c.path.is_file():
                raise ValueError(f"{c.path} is listed but missing")
            return c.path
    raise ValueError(f"{name} is not a reviewed screenshot for {asset_slug}")


def _media(asset_slug: str, e: dict[str, Any], out: pathlib.Path) -> pathlib.Path:
    if e.get("screen"):
        return _screen(asset_slug, str(e["screen"]))
    return _frame(asset_slug, e["file"], float(e["t"]), out)


def _crop(still: pathlib.Path, box: tuple[int, int, int, int], out: pathlib.Path) -> pathlib.Path:
    from PIL import Image

    Image.open(still).convert("RGB").crop(box).save(out, quality=95)
    return out


# --------------------------------------------------------------------------- the look


def look_for(kit: Any, asset_slug: str) -> Any:
    """The asset's `Look`, or the bare kit for an asset that declares none (GRS)."""
    from generation import grs_templates as T

    cfg = config(asset_slug) or {}
    if not any(cfg.get(k) for k in ("theme", "motif", "kickers", "footnote", "icon", "style")):
        return kit
    icon = cfg.get("icon")
    return T.Look(
        kit=kit,
        theme=dict(cfg.get("theme") or {}),
        motif=str(cfg.get("motif") or "cards"),
        kickers=dict(cfg.get("kickers") or {}),
        footnote=cfg.get("footnote"),
        icon=(REPO / str(icon)) if icon else None,
        style=str(cfg.get("style") or "flat"),
        ground_art=tuple(REPO / str(a) for a in (cfg.get("ground_art") or ())),
    )


# --------------------------------------------------------------------------- builders


@dataclasses.dataclass
class _Ctx:
    look: Any
    asset_slug: str
    cfg: dict[str, Any]
    work: pathlib.Path
    story: bool
    extra: dict[str, Any]
    name: str
    #: A builder may draw its own 9:16 Story and its own duplicate-gate stills.
    story_slide: pathlib.Path | None = None
    stills: tuple[pathlib.Path, ...] | None = None


Builder = Callable[[_Ctx, str], tuple[list[pathlib.Path], str]]


@dataclasses.dataclass(frozen=True)
class _Reg:
    build: Builder
    assets: frozenset[str] | None = None     # None: any asset with a bank


REGISTRY: dict[str, _Reg] = {}


def register(name: str, *, assets: tuple[str, ...] | None = None) -> Callable[[Builder], Builder]:
    def deco(fn: Builder) -> Builder:
        REGISTRY[name] = _Reg(fn, frozenset(assets) if assets else None)
        return fn
    return deco


def registered(template: str, asset_slug: str) -> bool:
    reg = REGISTRY.get(template)
    return reg is not None and (reg.assets is None or asset_slug in reg.assets)


def _T():
    from generation import grs_templates as T

    return T


# ----- Gin Rummy Super only ------------------------------------------------------


@register("hand_puzzle", assets=("ginrummysuper",))
def _hand_puzzle(c: _Ctx, key: str):
    from generation.gin_rules import discard_puzzle

    T = _T()
    puzzle = discard_puzzle(int(key))
    loose = len(puzzle.hand) + 1 - 1 - sum(len(m) for m in puzzle.melds_after)
    c.extra["puzzle_answer"] = puzzle.plain_explanation()
    c.extra["puzzle_options"] = [puzzle.answer.spoken(), puzzle.runner_up.spoken()]
    hook = "You're one card from gin. Which one goes?" if loose == 1 else "Which card do you throw?"
    slides = [T.render_hand_puzzle(c.look, puzzle, c.work / "s1.jpg", hook=hook)]
    describe = (
        f"A gin rummy hand of real playing cards on a green table: ten cards held plus the card just drawn "
        f"({puzzle.drawn.spoken()}), under the question \"{hook}\". The answer is NOT on the "
        f"image and must NOT appear or be hinted in the caption. Invite people to call their "
        f"discard in the comments, for example: \"{c.extra['puzzle_options'][0]}, or the "
        f"{c.extra['puzzle_options'][1]}?\" -- name both, never say which is right, and ask for "
        f"her reasoning rather than a one-word answer. Do "
        f"not say how close the hand is to gin or how much deadwood it holds."
    )
    return slides, describe


@register("puzzle_carousel", assets=("ginrummysuper",))
def _puzzle_carousel(c: _Ctx, key: str):
    from generation.gin_rules import discard_puzzle

    T = _T()
    puzzle = discard_puzzle(int(key))
    c.extra["puzzle_answer"] = puzzle.plain_explanation()
    c.extra["puzzle_options"] = [puzzle.answer.spoken(), puzzle.runner_up.spoken()]
    hook = "Which card goes? Answer on the next slide."
    slides = [
        T.render_hand_puzzle(c.look, puzzle, c.work / "s1.jpg", hook=hook),
        T.render_puzzle_answer(c.look, puzzle, c.work / "s2.jpg", page=2, pages=3),
        T.render_text_slide(
            c.look, {"kicker": "WHY IT WORKS", "headline": "Keep the melds, drop the loner.",
                     "body": puzzle.plain_explanation(), "cta": "Did you get it?"},
            c.work / "s3.jpg", page=3, pages=3),
    ]
    describe = (
        "A three-slide carousel. Slide 1: a gin rummy hand and the question "
        "\"Which card goes?\". Slide 2: the answer, the hand regrouped into its melds. "
        f"Slide 3: why -- {puzzle.plain_explanation()} Ask people to guess before they "
        "swipe and to say in the comments whether they got it."
    )
    return slides, describe


@register("room_ladder", assets=("ginrummysuper",))
def _room_ladder(c: _Ctx, key: str):
    e = _entry(c.cfg, "room_ladder", key)
    slides = [_T().render_room_ladder(c.look, e, c.work / "s1.jpg")]
    return slides, (
        f"The fifteen Gin Rummy Super rooms drawn as a ladder, Amateur at the bottom and Legend "
        f"at the top, with {', '.join(e.get('highlight', []))} highlighted, under \"{e['hook']}\". "
        f"Ask where she is on the ladder and where she's headed. Never imply money or luck; rooms are about skill.")


@register("minigame", assets=("ginrummysuper",))
def _minigame(c: _Ctx, key: str):
    e = _entry(c.cfg, "minigame", key)
    frame = _frame(c.asset_slug, e["file"], float(e["t"]), c.work / "frame.png")
    slides = [_T().render_minigame(c.look, frame, e, c.work / "s1.jpg")]
    return slides, (
        f"A real frame of the {e['name']} bonus in Gin Rummy Super, shown before anything is "
        f"revealed: \"{e['headline']}\" {e.get('sub', '')} Describe the feature; never mention "
        f"luck, prizes, amounts or winning.")


@register("minigame_carousel", assets=("ginrummysuper",))
def _minigame_carousel(c: _Ctx, key: str):
    T = _T()
    games = list(c.cfg.get("minigames") or [])
    n = len(games) + 1
    slides = [T.render_text_slide(
        c.look, {"kicker": "BETWEEN HANDS", "headline": "Little extras in Gin Rummy Super",
                 "body": "Free to play, between your hands. Swipe to see them."}, c.work / "s1.jpg", page=1, pages=n)]
    for i, g in enumerate(games, 2):
        frame = _frame(c.asset_slug, g["file"], float(g["t"]), c.work / f"frame{i}.png")
        slides.append(T.render_minigame(c.look, frame, g, c.work / f"s{i}.jpg", page=i, pages=n))
    return slides, ("A carousel touring the free bonus features between hands: "
                    + ", ".join(g["name"] for g in games)
                    + ". Each is shown before anything is revealed. Describe the features; never mention "
                      "luck, prizes, amounts or winning.")


# ----- Word Match only: the word puzzle, from the drawn puzzle lane ------------------


def _letter_set(key: str):
    from generation import letter_sets

    return letter_sets.letter_set_for(int(key))


def _answer_set(key: str):
    """
    A letter set whose all-tiles answer is a COMMON word, for posts that print it.

    `letter_set_for` draws pangrams from ENABLE, which is defensible but
    includes words like HAGRIDE and COQUETS -- correct, and a poor reveal. A post
    that SHOWS the answer walks a deterministic sequence of seeds (`<id>:0`,
    `<id>:1`, ...) until the pangram is on the common-words display list
    (`story_concepts.load_display_words`). Same item, same set, always.
    """
    from generation import letter_sets, story_concepts

    common = story_concepts.load_display_words() or frozenset()
    for attempt in range(60):
        ls = letter_sets.letter_set_for(f"{key}:{attempt}")  # type: ignore[arg-type]
        if ls.pangram.lower() in common:
            return ls
    return letter_sets.letter_set_for(int(key))


def _found_words(ls: Any, *, n: int = 3) -> list[str]:
    """A few common words from the set, longest first, never the answer itself."""
    from generation import story_concepts

    common = story_concepts.load_display_words() or frozenset()
    words = [w for w in ls.solutions if w in common and w != ls.pangram and 4 <= len(w) <= 6]
    words.sort(key=lambda w: (-len(w), w))
    return [w.upper() for w in words[:n]]


def _puzzle_card(c: _Ctx, out: pathlib.Path, *, letters: str, headline: str, cta: str | None,
                 slots: int | None = None, layout: str = "feed") -> pathlib.Path:
    from generation.puzzle_card import render_puzzle_card

    if getattr(c.look, "style", "flat") == "game":
        # Operator 2026-10-07: the puzzle in the game's own look (cards, table,
        # meadow). The table box is what changes between puzzles, so it is
        # what the duplicate gate hashes (`_band`).
        path, box = _T().render_word_puzzle(c.look, out, letters=letters, headline=headline, cta=cta,
                                            slots=slots, story=layout == "story")
        c.extra.setdefault("_bands", {})[str(path)] = box
        return path
    kit = getattr(c.look, "kit", c.look)
    return render_puzzle_card(out, layout=layout, brand_kit=kit, letters=letters, headline=headline,
                              cta=cta, answer_slots=slots)


def _band(c: _Ctx, card: pathlib.Path, name: str) -> pathlib.Path:
    from PIL import Image

    from generation.puzzle_card import tile_band

    out = c.work / f"phash-{name}.jpg"
    box = (c.extra.get("_bands") or {}).get(str(card))
    img = Image.open(card).convert("RGB")
    (img.crop(box) if box else tile_band(img)).save(out, quality=95)
    return out


#: On-image CTAs for the word puzzle. The playbook blueprint's "Best word in the
#: comments" is close to comment-a-token bait; these ask for her own answer.
_PUZZLE_CTAS = (
    "What's the longest word you found?",
    "Which word did you spot first?",
    "How many did you get?",
)


def _seeded_pick(options: tuple[str, ...], key: str) -> str:
    import hashlib

    return options[int(hashlib.sha256(f"wm-cta:{key}".encode()).hexdigest(), 16) % len(options)]


@register("word_puzzle", assets=("word-match",))
def _word_puzzle(c: _Ctx, key: str):
    """Archetype 1, The Daily Puzzle: seven tiles from the dictionary, the count stated."""
    from generation import letter_sets

    ls = _letter_set(key)
    hook, _ = letter_sets.blueprint_copy(ls)
    cta = _seeded_pick(_PUZZLE_CTAS, key)
    c.extra["letters"] = ls.letters
    c.extra["solutions"] = len(ls.solutions)
    c.extra["pangram"] = ls.pangram.upper()
    card = _puzzle_card(c, c.work / "s1.jpg", letters=ls.letters, headline=hook, cta=cta)
    c.stills = (_band(c, card, "s1"),)
    if c.story:
        c.story_slide, c.stills = _word_story(c, key, ls, hook, cta)
    describe = (
        f"A daily word puzzle: {len(ls.letters)} letter tiles, {' '.join(ls.letters)}, under the "
        f"hook \"{hook}\". There are {len(ls.solutions)} words of three or more letters in them "
        f"and one uses every tile. Do NOT state or hint any answer, and do not say how many most "
        f"people find. Ask for the longest word she found, in her own words."
    )
    return [card], describe


def _word_story(c: _Ctx, key: str, ls: Any, hook: str, cta: str):
    """A 9:16 Story: a duel or a ladder when the letters carry one, else the tall card."""
    from generation import story_concepts
    from generation.puzzle_card import render_duel_story, render_ladder_story, story_style_for

    kit = getattr(c.look, "kit", c.look)
    out = c.work / "story.jpg"
    if getattr(c.look, "style", "flat") == "game":
        _puzzle_card(c, out, letters=ls.letters, headline=hook, cta=cta, layout="story")
        return out, (_band(c, out, "story"),)
    story = story_concepts.plan_story(int(key), c.asset_slug)
    style = story_style_for(story_concepts.look_index(int(key)))
    seed = story_concepts.look_seed(int(key))
    if isinstance(story, story_concepts.DuelStory):
        render_duel_story(out, brand_kit=kit, letters=story.letters, yours=story.yours, theirs=story.theirs,
                          headline=story.headline, cta="Which would you play, and why?", style=style, seed=seed)
    elif story is not None:
        render_ladder_story(out, brand_kit=kit, rungs=list(story.rungs), withheld=story.withheld,
                            headline=story.headline, cta="What's your word for the top rung?",
                            style=style, seed=seed, letters=story.letters)
    else:
        _puzzle_card(c, out, letters=ls.letters, headline=hook, cta=cta, layout="story")
    return out, (out,)


@register("longest_word", assets=("word-match",))
def _longest_word(c: _Ctx, key: str):
    """Archetype 2, The Longest Word: the tiles and one empty slot per letter of the answer."""
    ls = _answer_set(key)
    n = len(ls.letters)
    hook = f"{n} letters. One word uses all of them."
    c.extra["letters"] = ls.letters
    c.extra["pangram"] = ls.pangram.upper()
    card = _puzzle_card(c, c.work / "s1.jpg", letters=ls.letters, headline=hook,
                        cta="Can you fill every slot?", slots=n)
    c.stills = (_band(c, card, "s1"),)
    return [card], (
        f"The Longest Word: {n} letter tiles ({' '.join(ls.letters)}) with {n} empty slots beneath, "
        f"under \"{hook}\". One real word uses every tile. Do NOT state, spell or hint it. Ask how "
        f"long it took her, or what her best try was, in her own words.")


@register("word_puzzle_carousel", assets=("word-match",))
def _word_puzzle_carousel(c: _Ctx, key: str):
    """The Longest Word with its answer on slide 2 -- the pangram the set was built from."""
    T = _T()
    ls = _answer_set(key)
    n = len(ls.letters)
    answer = ls.pangram.upper()
    found = _found_words(ls)
    c.extra["letters"] = ls.letters
    c.extra["pangram"] = answer
    # Slides 1-2 are the puzzle card itself, whose headline owns the top band,
    # so they carry no page pill: the CTA says "swipe" in words instead.
    s1 = _puzzle_card(c, c.work / "s1.jpg", letters=ls.letters,
                      headline=f"{n} letters. One word uses all of them. Answer on the next slide.",
                      cta="Got it? Swipe.", slots=n)
    s2 = _puzzle_card(c, c.work / "s2.jpg", letters=answer, headline=f"The {n}-letter word: {answer}",
                      cta="Did you get it? Swipe.")
    s3 = T.render_text_slide(
        c.look, {"kicker": "IN THE SAME SEVEN TILES" if n == 7 else "IN THE SAME TILES",
                 "headline": f"{len(ls.solutions)} words in all",
                 "tiles": found,
                 "body": "A few of them. Three letters or longer, every one a real word.",
                 "cta": "What was your best?"},
        c.work / "s3.jpg", page=3, pages=3)
    c.stills = (_band(c, s1, "s1"), _band(c, s2, "s2"), _crop(s3, TEXT_REGION, c.work / "phash-s3.jpg"))
    return [s1, s2, s3], (
        f"A three-slide word puzzle carousel. Slide 1: {n} letter tiles ({' '.join(ls.letters)}) with "
        f"{n} empty slots -- one word uses every tile. Slide 2: the answer, {answer}, spelled in the "
        f"tiles. Slide 3: there are {len(ls.solutions)} words of three or more letters in the set, "
        f"with a few shown: {', '.join(found)}. Ask her to guess before swiping and to say whether "
        f"she got it. Do not put the answer in the caption.")


# ----- any asset with a bank ----------------------------------------------------


@register("rule_card")
def _rule_card(c: _Ctx, key: str):
    e = _entry(c.cfg, "rule_card", key)
    slides = [_T().render_rule_card(c.look, e, c.work / "s1.jpg")]
    ex = e.get("example") or {}
    if "result" in ex:
        worked = f" Worked example: {ex['text']} {ex['result']}."
    elif ex.get("tiles"):
        worked = f" Example on the card: the words {', '.join(ex['tiles'])} drawn as tiles."
    else:
        worked = ""
    if c.asset_slug == "ginrummysuper":
        return slides, (f"A 'Gin Rummy 101' rule card titled \"{e['title']}\": {e['body']} Worked example: "
                        f"{e['example']['text']} {e['example']['result']}. Teach plainly; ask a question about it.")
    return slides, (f"A rule card titled \"{e['title']}\": {e['body']}{worked} State only the rule as "
                    f"written here. Teach plainly; ask a real question about it.")


@register("two_option")
def _two_option(c: _Ctx, key: str):
    e = _entry(c.cfg, "two_option", key)
    slides = [_T().render_two_option(c.look, e, c.work / "s1.jpg")]
    return slides, (f"A two-option question card: \"{e['question']}\" A: {e['a']}. B: {e['b']}. "
                    f"Ask which she'd choose and why, in her own words. Never ask for a one-letter or one-word reply.")


@register("which_game")
def _which_game(c: _Ctx, key: str):
    e = _entry(c.cfg, "which_game", key)
    slides = [_T().render_two_option(c.look, e, c.work / "s1.jpg")]
    return slides, (f"A question card: \"{e['question']}\" One: {e['a']}. Two: {e['b']}. Ask which "
                    f"kind of game she'd try first and why, in her own words. Name no game or publisher. "
                    f"Never ask for a one-number or one-word reply.")


@register("this_or_that")
def _this_or_that(c: _Ctx, key: str):
    e = _entry(c.cfg, "this_or_that", key)
    slides = [_T().render_this_or_that(c.look, e, c.work / "s1.jpg")]
    return slides, (f"A 'This or that?' card. {e['context']} 1: {e['this']}, or 2: {e['that']}. "
                    f"Ask which one is her, and why. Light and warm. Never ask for a one-number or one-word reply.")


@register("nemesis")
def _nemesis(c: _Ctx, key: str):
    e = _entry(c.cfg, "nemesis", key)
    slides = [_T().render_nemesis(c.look, e, c.work / "s1.jpg")]
    return slides, (f"A 'nemesis' card: two hands facing off across a green table, \"{e['hook']}\" "
                    f"({e['left']} vs {e['right']}). Ask her about her own nemesis -- who they are "
                    f"to her and what makes them so hard to beat. Never ask her to tag anyone.")


@register("word_duel")
def _word_duel(c: _Ctx, key: str):
    e = _entry(c.cfg, "word_duel", key)
    slides = [_T().render_nemesis(c.look, e, c.work / "s1.jpg")]
    return slides, (f"A 1v1 word duel card: your letter tiles spelling {e.get('hand', 'DUEL')} against "
                    f"an opponent's face-down tiles, under \"{e['hook']}\" ({e['left']} vs {e['right']}). "
                    f"Ask about the person she always ends up dueling with words -- who they are to her "
                    f"and the story of one game. Never ask her to tag anyone.")


@register("who_taught")
def _who_taught(c: _Ctx, key: str):
    e = _entry(c.cfg, "who_taught", key)
    slides = [_T().render_who_taught(c.look, e, c.work / "s1.jpg")]
    what = "play gin rummy" if c.asset_slug == "ginrummysuper" else "love words"
    if c.asset_slug == "ginrummysuper":
        return slides, (f"A warm, text-led card: \"{e['hook']}\" {e.get('sub', '')} Ask her to tell the story "
                        f"of who taught her. Never ask her to tag anyone. The post is about the memory, not the sell.")
    return slides, (f"A warm, text-led card: \"{e['hook']}\" {e.get('sub', '')} Ask her to tell the story "
                    f"of who taught her to {what}. Never ask her to tag anyone. The post is about the memory, "
                    f"not the sell.")


@register("moment")
def _moment(c: _Ctx, key: str):
    e = _entry(c.cfg, "moment", key)
    media = _media(c.asset_slug, e, c.work / "frame.png")
    slides = [_T().render_moment(c.look, media, e, c.work / "s1.jpg")]
    if c.asset_slug == "ginrummysuper":
        return slides, f"A real frame from a Gin Rummy Super hand, framed: \"{e['headline']}\" {e.get('sub', '')}"
    return slides, f"A real frame from {c.name}, framed: \"{e['headline']}\" {e.get('sub', '')}".rstrip()


@register("product_screen")
def _product_screen(c: _Ctx, key: str):
    e = _entry(c.cfg, "product_screen", key)
    media = _media(c.asset_slug, e, c.work / "frame.png")
    slides = [_T().render_moment(c.look, media, e, c.work / "s1.jpg")]
    return slides, (f"A real, uncropped capture of {e.get('shows', 'the ' + c.name + ' site')}, framed under "
                    f"\"{e['headline']}\" {e.get('sub', '')} Describe only what the screen shows. "
                    f"State no amount of money.")


# ----- 2026-10-21: cross-promotion between the studio's own games -----------------
#
# OPERATOR, 2026-10-21: on Gin Rummy Super's channels, posts for Word Match
# titled "Have you tried our other games?" with Word Match's Singular link, and
# the reverse on Word Match's channels, twice a week each. The post is drawn in
# the PROMOTED game's look, from the promoted game's own reviewed media, and
# links to the promoted game (`generation_stage._build_template_item` reads
# `extra["promoted_asset"]`). Never rotation-picked: it is in no asset's
# `targets_per_week`, so only `strategy.cross_promo` schedules it, with the
# template id written at planning time. Kept out of learning by that id
# (`learning.scoring`): a post about another game says nothing about the host's.
#
# GIN RUMMY SUPER ON WORD MATCH, operator 2026-10-21 ("Both, with 18+ wording"):
# GRS is 18+ (simulated gambling) and Word Match's audience is 13+, so those
# entries say "For players 18+." on the image and carry a `copy_note` the
# caption must follow, and their frames are cropped below the coin bar
# (`crop_top`) so no balance or multiplier is shown.

CROSS_PROMO = "cross_promo"


@register(CROSS_PROMO, assets=("ginrummysuper", "word-match"))
def _cross_promo(c: _Ctx, key: str):
    from generation.brand_kit import load_brand_kit
    from PIL import Image

    e = _entry(c.cfg, CROSS_PROMO, key)
    other = str(e["promote"])
    if other == c.asset_slug:
        raise ValueError(f"{c.asset_slug} cannot cross-promote itself")
    look = look_for(load_brand_kit(other), other)
    if getattr(look, "ground_art", ()):
        import hashlib

        h = int(hashlib.sha256(f"ground:{CROSS_PROMO}:{key}".encode()).hexdigest(), 16)
        look = dataclasses.replace(look, ground_index=h % len(look.ground_art))
    media = _media(other, e, c.work / "frame.png")
    if e.get("crop_top"):
        shot = Image.open(media).convert("RGB")
        top = int(shot.height * float(e["crop_top"]))
        media = c.work / "cropped.png"
        shot.crop((0, top, shot.width, shot.height)).save(media)
    slides = [_T().render_moment(look, media, e, c.work / "s1.jpg")]
    record = compliance.load_asset_record(other)
    # The short name captions use; GRS declares none, and its record's `name`
    # is the store title (Word Match's is "Word Match: 1v1 Word Duel").
    name = str((config(other) or {}).get("copy_name") or record.get("name") or other)
    c.extra["promoted_asset"] = other
    notes = record.get("qa_vision_notes")
    if notes:
        c.extra["vision_notes"] = f"This post shows {name}, a sister game, not {c.name}. " + " ".join(str(notes).split())
    return slides, (
        f"FOR THIS POST, read before anything else: this is a CROSS-PROMOTION. It is posted on "
        f"{c.name}'s page but is about {name}, another game from the same studio. The image shows "
        f"a real screen from {name} under \"{e['headline']}\" {e.get('sub', '')} Write a short, warm "
        f"caption that invites people who enjoy {c.name} to try {name}, and describe only what the "
        f"screen shows and what {name} is. The link to {name} is added for you below the caption "
        f"or in the first comment: do not write a link, a URL or 'link in bio'. Do not compare the "
        f"two games or say one is better. {e.get('copy_note', '')}").rstrip()


@register("straight_answer")
def _straight_answer(c: _Ctx, key: str):
    e = _entry(c.cfg, "straight_answer", key)
    slides = [_T().render_straight_answer(c.look, e, c.work / "s1.jpg")]
    return slides, (f"A straight-answer card. The question people ask: \"{e['question']}\" The answer: "
                    f"\"{e['answer']}\" {e.get('body', '')} Keep the caption as plain as the card; "
                    f"ask what else she'd want to know before trying it.")


@register("step_card")
def _step_card(c: _Ctx, key: str):
    e = _entry(c.cfg, "step_card", key)
    slides = [_T().render_step_card(c.look, e, c.work / "s1.jpg")]
    return slides, (f"A single how-it-works step card, step {e['step']}: \"{e['headline']}\" "
                    f"{e.get('body', '')} Explain this one step plainly; ask a real question about it.")


def _statement(template: str):
    def build(c: _Ctx, key: str):
        e = _entry(c.cfg, template, key)
        slides = [_T().render_statement(c.look, e, c.work / "s1.jpg")]
        points = " ".join(e.get("points") or [])
        return slides, (f"A plain text-led card with the real brand icon: \"{e['headline']}\" "
                        f"{e.get('body', '')} {points} Say it as plainly as the card does; ask a real "
                        f"question.").replace("  ", " ")
    return build


register("no_app")(_statement("no_app"))
register("wallet_spotlight")(_statement("wallet_spotlight"))


def _slides_carousel(template: str):
    """A carousel built from a bank entry's `slides` list. Each slide has a `style`."""
    def build(c: _Ctx, key: str):
        T = _T()
        e = _entry(c.cfg, template, key)
        n = len(e["slides"])
        slides = []
        for i, s in enumerate(e["slides"], 1):
            style = s.get("style", "text")
            out = c.work / f"s{i}.jpg"
            if style == "step":
                slides.append(T.render_step_card(c.look, s, out, page=i, pages=n))
            elif style == "answer":
                slides.append(T.render_straight_answer(c.look, s, out, page=i, pages=n))
            elif style == "statement":
                slides.append(T.render_statement(c.look, s, out, page=i, pages=n))
            elif style == "screen":
                media = _media(c.asset_slug, s, c.work / f"frame{i}.png")
                slides.append(T.render_moment(c.look, media, s, out, page=i, pages=n))
            else:
                slides.append(T.render_text_slide(c.look, s, out, page=i, pages=n))

        def line(s: dict[str, Any]) -> str:
            head = s.get("headline") or s.get("question", "")
            tail = s.get("body") or s.get("answer", "")
            note = f" [{s['note']}]" if s.get("note") else ""
            return f"{head} -- {tail}{note}"

        if template == "player_types":
            return slides, (f"A {n}-slide 'which player are you?' carousel. " + " | ".join(
                f"Slide {i}: {s['headline']} -- {s.get('body', '')}" for i, s in enumerate(e["slides"], 1))
                + " Funny and affectionate, never mean. Ask which one she is -- or who at her table is "
                  "which -- and why, in her own words. Never ask her to tag anyone.")
        if c.asset_slug == "ginrummysuper":
            return slides, (f"A {n}-slide teaching carousel. " + " | ".join(
                f"Slide {i}: {s['headline']} -- {s.get('body', '')}" for i, s in enumerate(e["slides"], 1))
                + " Invite people to swipe and to try it in their next hand.")
        describe = (f"A {n}-slide carousel. " + " | ".join(
            f"Slide {i}: {line(s)}" for i, s in enumerate(e["slides"], 1))
            + " Invite people to swipe through.")
        return slides, describe
    return build


register("teach_carousel")(_slides_carousel("teach_carousel"))
register("how_it_works")(_slides_carousel("how_it_works"))
register("faq_carousel")(_slides_carousel("faq_carousel"))
register("player_types")(_slides_carousel("player_types"))


# ----- 2026-10-07, round 4: the shareable formats (any asset with a bank) ---------


@register("red_flags")
def _red_flags(c: _Ctx, key: str):
    e = _entry(c.cfg, "red_flags", key)
    slides = [_T().render_list_card(c.look, e, c.work / "s1.jpg")]
    items = "; ".join(e["items"])
    return slides, (f"A funny list card, \"{e['title']}\": {items}. Keep the joke light and affectionate -- "
                    f"never mean about real people. Ask her for her own, in her own words. "
                    f"Never ask her to tag anyone.")


@register("hot_take")
def _hot_take(c: _Ctx, key: str):
    e = _entry(c.cfg, "hot_take", key)
    slides = [_T().render_quote(c.look, e, c.work / "s1.jpg")]
    return slides, (f"A hot-take card: \"{e['quote']}\". Playful, not preachy. Ask whether she agrees and, "
                    f"more importantly, why -- a real reason, not a yes or no.")


@register("finish_line")
def _finish_line(c: _Ctx, key: str):
    e = _entry(c.cfg, "finish_line", key)
    slides = [_T().render_quote(c.look, e, c.work / "s1.jpg")]
    return slides, (f"A finish-the-sentence card: \"{e['quote']}\". Invite her to finish it in her own words; "
                    f"do not finish it for her, and do not ask for a single word or emoji.")


@register("expect_reality")
def _expect_reality(c: _Ctx, key: str):
    e = _entry(c.cfg, "expect_reality", key)
    slides = [_T().render_expect_reality(c.look, e, c.work / "s1.jpg")]
    return slides, (f"An expectation-versus-reality card: \"{e.get('title', 'Expectation vs reality')}\" -- "
                    f"{e.get('expect_note', 'the hand you hope for')} against {e.get('reality_note', 'the hand you get')}, "
                    f"shown with real cards. Funny and relatable; ask which one her last game looked like.")


# --------------------------------------------------------------------------- build


def _neutral(text: str) -> str:
    """
    The shared briefs say "she" because GRS's audience is a woman 45+ ([V] in its
    record). Word Match's record says its demographic is NOT ESTABLISHED and
    ClickBid's is "All", so their briefs address the reader, not a persona.
    """
    import re

    for pat, rep in ((r"\bshe'd\b", "they'd"), (r"\bShe'd\b", "They'd"), (r"\bher own\b", "their own"),
                     (r"\bshe\b", "they"), (r"\bher\b", "them")):
        text = re.sub(pat, rep, text)
    return text.replace("which one is them", "which one they are")


def build(
    kit: Any,
    *,
    asset_slug: str,
    template: str,
    key: str,
    content_format: str | None,
    work: pathlib.Path,
) -> Built:
    """Render one post. Stories get the single template on a 9:16 ground."""
    from generation import grs_templates as T

    cfg = config(asset_slug) or {}
    if not registered(template, asset_slug):
        raise ValueError(f"{template} is not a drawn template for {asset_slug}")
    work.mkdir(parents=True, exist_ok=True)
    story = str(content_format or "").lower().startswith("story")
    look = look_for(kit, asset_slug)
    if getattr(look, "ground_art", ()):
        # Rotate the game backgrounds post by post, deterministically: the same
        # template and key always get the same ground.
        import hashlib

        h = int(hashlib.sha256(f"ground:{template}:{key}".encode()).hexdigest(), 16)
        look = dataclasses.replace(look, ground_index=h % len(look.ground_art))
    ctx = _Ctx(look=look, asset_slug=asset_slug, cfg=cfg, work=work, story=story, extra={},
               name=str(cfg.get("copy_name") or "Gin Rummy Super"))
    slides, describe = REGISTRY[template].build(ctx, key)

    rules = copy_rules(asset_slug)
    if asset_slug != "ginrummysuper":
        describe = _neutral(describe)
    if rules:
        # Read FIRST: the stage appends Gin Rummy Super's persona after this.
        describe = f"VOICE FOR THIS POST, which overrides any persona or emoji list below: {rules}\n\n{describe}"

    if ctx.stills is not None:
        stills = ctx.stills
    else:
        region = PHASH_REGION.get(template, TEXT_REGION)
        stills = tuple(_crop(s, region, work / f"phash-{s.stem}.jpg") for s in slides)
    if story:
        if len(slides) > 1:
            raise ValueError("a Story cannot carry a carousel")
        slides = [ctx.story_slide or T.as_story(look, slides[0], work / "story.jpg")]
        if ctx.story_slide is None:
            stills = stills[:1]
    return Built(template, key, tuple(slides), tuple(stills), describe, ctx.extra)


# ----- 2026-10-13: Blitzmate chess puzzles -----------------------------------------


@functools.lru_cache(maxsize=1)
def _chess_bank() -> tuple[dict[str, str], ...]:
    """The verified puzzle bank (data/chess/puzzles.csv; see data/chess/SOURCE.md)."""
    import csv

    path = REPO / "data" / "chess" / "puzzles.csv"
    with open(path, encoding="utf-8") as f:
        return tuple(csv.DictReader(f))


def _chess_puzzle_for(key: str, *, kind: str | None = None) -> dict[str, str]:
    """One puzzle per item, deterministic: a hash of the item id into the bank."""
    import hashlib

    bank = [p for p in _chess_bank() if kind is None or p["kind"] == kind]
    h = int(hashlib.sha256(f"blitzmate-puzzle:{key}".encode()).hexdigest(), 16)
    return bank[h % len(bank)]


def _mate_words(p: dict[str, str]) -> tuple[str, str]:
    side = "White" if p["to_move"] == "white" else "Black"
    n = "1" if p["kind"] == "mateIn1" else "2"
    return side, n


_CHESS_HOOKS = (
    "Find the checkmate.",
    "One move. Find it.",
    "Mate is on the board. Where?",
    "Your move. Finish it.",
    "Spot it before your clock runs out.",
)
_CHESS_CTAS = ("Your move?", "How fast did you see it?", "Got it?")


@register("chess_puzzle", assets=("blitzmate",))
def _chess_puzzle(c: _Ctx, key: str):
    """Mate in 1 or 2 from the verified bank. The answer is never on the image."""
    p = _chess_puzzle_for(key)
    side, n = _mate_words(p)
    hook = _seeded_pick(_CHESS_HOOKS, key)
    cta = _seeded_pick(_CHESS_CTAS, key)
    kicker = f"{side.upper()} TO MOVE · MATE IN {n}"
    out = c.work / "s1.jpg"
    path, box = _T().render_chess_puzzle(c.look, out, fen=p["fen"], kicker=kicker, headline=hook, cta=cta,
                                         last_move=p["last_move"], story=c.story)
    c.extra["_bands"] = {str(path): box}
    c.extra["puzzle_answer"] = p["solution_san"]
    c.stills = (_band(c, path, "s1"),)
    if c.story:
        c.story_slide = path
    return [path], (
        f"A chess puzzle on Blitzmate's board: {side} to move and mate in {n}. Headline: \"{hook}\". "
        f"The answer is NOT on the image and must NOT appear or be hinted in the caption. Ask how "
        f"long it took her to see it, or what she would play, in her own words. Talk only about the "
        f"chess: the board, the move, the clock.")


@register("chess_puzzle_carousel", assets=("blitzmate",))
def _chess_puzzle_carousel(c: _Ctx, key: str):
    """Mate in 2 with the answer on slide 2: the first move as an arrow, the line spelled out."""
    p = _chess_puzzle_for(key, kind="mateIn2")
    side, n = _mate_words(p)
    T = _T()
    first = p["solution_uci"].split()[0]
    s1, b1 = T.render_chess_puzzle(c.look, c.work / "s1.jpg", fen=p["fen"], kicker=f"{side.upper()} TO MOVE · MATE IN {n}",
                                   headline="Find the mate. Answer on the next slide.", cta="Swipe for it",
                                   last_move=p["last_move"], page=1, pages=2)
    line = p["solution_san"]
    s2, b2 = T.render_chess_puzzle(c.look, c.work / "s2.jpg", fen=p["fen"], kicker="THE ANSWER",
                                   headline=line.split()[0] + " starts it.", sub=f"The line: {line}",
                                   cta="Did you see it?", arrows=(first,), page=2, pages=2)
    c.extra["_bands"] = {str(s1): b1, str(s2): b2}
    c.stills = (_band(c, s1, "s1"), _band(c, s2, "s2"))
    return [s1, s2], (
        f"A two-slide chess puzzle carousel: {side} to move, mate in {n}. Slide 2 shows the answer "
        f"({line}). Ask her to call her move before swiping and to say whether she found it. Do not put "
        f"the answer in the caption. Talk only about the chess: the board, the move, the clock.")


# ----- 2026-12-01: Blitzmate tactic riddles (not mates) ---------------------------
#
# Operator 2026-12-01: riddles beyond "find the checkmate". A SEPARATE bank
# (data/chess/tactics.csv) on purpose: the mate templates above and E4's read
# all of puzzles.csv and label every row "MATE IN n", so a tactic row there
# would be mislabelled. Two kinds: `winMaterial` (fork, pin, skewer, hanging
# piece, discovered attack) and `defend` (the only move that holds).
#
# What is verified: every row replays legally under python-chess and is not a
# mate (ops/build_chess_tactics.py). What is NOT re-verified here: that the
# answer is the ONLY good move. That rests on Lichess's own Stockfish-checked
# generator (see data/chess/SOURCE.md), so copy says "the winning move", never
# "the only move".


@functools.lru_cache(maxsize=1)
def _tactic_bank() -> tuple[dict[str, str], ...]:
    import csv

    path = REPO / "data" / "chess" / "tactics.csv"
    with open(path, encoding="utf-8") as f:
        return tuple(csv.DictReader(f))


def _tactic_for(key: str) -> dict[str, str]:
    import hashlib

    bank = _tactic_bank()
    h = int(hashlib.sha256(f"blitzmate-tactic:{key}".encode()).hexdigest(), 16)
    return bank[h % len(bank)]


#: The riddle each kind asks. The theme is NOT named on the riddle (it is the
#: hint); it is named on the answer slide.
_TACTIC_ASK = {
    "winMaterial": ("WIN MATERIAL", ("Find the winning move.", "Win material. Find the move.",
                                     "There's a shot here. Where?")),
    "defend": ("FIND THE SAVE", ("You're in trouble. Find the save.", "Find the move that holds.",
                                 "Don't panic. Find the defense.")),
}
_TACTIC_CTAS = ("Your move?", "What do you play?", "Got it?")
_THEME_WORDS = {
    "fork": "a fork", "pin": "a pin", "skewer": "a skewer", "hangingPiece": "a free piece",
    "discoveredAttack": "a discovered attack", "doubleAttack": "a double attack",
    "defensiveMove": "the defense", "equality": "the save",
}


def _tactic_words(p: dict[str, str], key: str) -> tuple[str, str, str]:
    side = "White" if p["to_move"] == "white" else "Black"
    label, hooks = _TACTIC_ASK[p["kind"]]
    return side, f"{side.upper()} TO MOVE · {label}", _seeded_pick(hooks, key)


@register("chess_tactic", assets=("blitzmate",))
def _chess_tactic(c: _Ctx, key: str):
    """A win-material or must-defend riddle. The answer is never on the image."""
    p = _tactic_for(key)
    side, kicker, hook = _tactic_words(p, key)
    cta = _seeded_pick(_TACTIC_CTAS, key)
    path, box = _T().render_chess_puzzle(c.look, c.work / "s1.jpg", fen=p["fen"], kicker=kicker, headline=hook,
                                         cta=cta, last_move=p["last_move"], story=c.story)
    c.extra["_bands"] = {str(path): box}
    c.extra["puzzle_answer"] = p["solution_san"]
    c.stills = (_band(c, path, "s1"),)
    if c.story:
        c.story_slide = path
    task = "win material" if p["kind"] == "winMaterial" else "find the move that holds"
    return [path], (
        f"A chess riddle on Blitzmate's board: {side} to move and {task}. Headline: \"{hook}\". "
        f"The answer is NOT on the image and must NOT appear or be hinted in the caption, and do "
        f"not name the tactic. Ask what the reader would play, in their own words. Talk only about the "
        f"chess: the board, the move, the clock.")


@register("chess_tactic_carousel", assets=("blitzmate",))
def _chess_tactic_carousel(c: _Ctx, key: str):
    """The riddle on slide 1; slide 2 names the tactic and arrows the answer."""
    p = _tactic_for(key)
    side, kicker, hook = _tactic_words(p, key)
    T = _T()
    first = p["solution_uci"].split()[0]
    line = p["solution_san"]
    theme = _THEME_WORDS.get(p["theme"], "the shot")
    s1, b1 = T.render_chess_puzzle(c.look, c.work / "s1.jpg", fen=p["fen"], kicker=kicker,
                                   headline=hook.rstrip(".") + ". Answer on the next slide.", cta="Swipe for it",
                                   last_move=p["last_move"], page=1, pages=2)
    s2, b2 = T.render_chess_puzzle(c.look, c.work / "s2.jpg", fen=p["fen"], kicker=f"THE ANSWER · {theme.upper()}",
                                   headline=line.split()[0] + " does it.",
                                   sub=f"The line: {line}" if " " in line else None,
                                   cta="Did you see it?", arrows=(first,), page=2, pages=2)
    c.extra["_bands"] = {str(s1): b1, str(s2): b2}
    c.stills = (_band(c, s1, "s1"), _band(c, s2, "s2"))
    return [s1, s2], (
        f"A two-slide chess riddle carousel: {side} to move. Slide 2 shows the answer ({line}), "
        f"{theme}. Ask the reader to call their move before swiping and to say whether they found it. Do not "
        f"put the answer or the tactic's name in the caption. Talk only about the chess: the board, "
        f"the move, the clock.")


# ----- 2026-10-16: E4 Chess Trainer -------------------------------------------------
#
# E4 IS NOT BLITZMATE (operator 2026-10-16: "make sure we dont confuse this with
# blitzmate"). Same verified Lichess bank, but E4's own templates: a separate
# selection seed, the EASIER end of the bank (E4 coaches beginners, kids and
# adults), and a calm coach's voice -- no clock, no speed, never shaming -- in
# E4's own kit (teal board, gold accent, its own copy of its pieces).

E4_MAX_RATING = 1400


def _e4_puzzle_for(key: str, *, kind: str | None = None) -> dict[str, str]:
    import hashlib

    bank = [p for p in _chess_bank()
            if int(p["rating"]) <= E4_MAX_RATING and (kind is None or p["kind"] == kind)]
    h = int(hashlib.sha256(f"e4-puzzle:{key}".encode()).hexdigest(), 16)
    return bank[h % len(bank)]


_E4_HOOKS = (
    "Take your time. One move wins.",
    "Look for the checkmate.",
    "There's a mate here. Can you see it?",
    "Find the move a coach would point to.",
)
_E4_CTAS = ("What would you play?", "Found it?", "Your move?")
_E4_TALK = (
    "Write as a calm, patient coach talking to a parent or an adult learner -- never to a "
    "child directly. No time pressure, no speed, no clock, no rating, no engine numbers, "
    "and never shame a wrong answer.")


@register("e4_puzzle", assets=("e4-chess-trainer",))
def _e4_puzzle(c: _Ctx, key: str):
    """A calm mate-in-1 or 2 on E4's board. The answer is never on the image."""
    p = _e4_puzzle_for(key)
    side, n = _mate_words(p)
    hook = _seeded_pick(_E4_HOOKS, key)
    cta = _seeded_pick(_E4_CTAS, key)
    path, box = _T().render_chess_puzzle(c.look, c.work / "s1.jpg", fen=p["fen"],
                                         kicker=f"{side.upper()} TO MOVE · MATE IN {n}", headline=hook,
                                         cta=cta, last_move=p["last_move"], story=c.story)
    c.extra["_bands"] = {str(path): box}
    c.extra["puzzle_answer"] = p["solution_san"]
    c.stills = (_band(c, path, "s1"),)
    if c.story:
        c.story_slide = path
    return [path], (
        f"A chess puzzle on E4 Chess Trainer's board: {side} to move and mate in {n}. Headline: "
        f"\"{hook}\". The answer is NOT on the image and must NOT appear or be hinted in the caption. "
        f"Invite the reader to look for it and say what they would play, in their own words. "
        + _E4_TALK)


@register("e4_puzzle_carousel", assets=("e4-chess-trainer",))
def _e4_puzzle_carousel(c: _Ctx, key: str):
    """Mate in 2, the answer on slide 2 with the whole line written out."""
    p = _e4_puzzle_for(key, kind="mateIn2")
    side, n = _mate_words(p)
    T = _T()
    first = p["solution_uci"].split()[0]
    line = p["solution_san"]
    s1, b1 = T.render_chess_puzzle(c.look, c.work / "s1.jpg", fen=p["fen"],
                                   kicker=f"{side.upper()} TO MOVE · MATE IN {n}",
                                   headline="Take your time. The answer is on the next slide.",
                                   cta="Then swipe", last_move=p["last_move"], page=1, pages=2)
    s2, b2 = T.render_chess_puzzle(c.look, c.work / "s2.jpg", fen=p["fen"], kicker="THE ANSWER",
                                   headline=line.split()[0] + " starts it.", sub=f"The whole line: {line}",
                                   cta="Did you find it?", arrows=(first,), page=2, pages=2)
    c.extra["_bands"] = {str(s1): b1, str(s2): b2}
    c.stills = (_band(c, s1, "s1"), _band(c, s2, "s2"))
    return [s1, s2], (
        f"A two-slide chess puzzle carousel on E4 Chess Trainer's board: {side} to move, mate in "
        f"{n}. Slide 2 shows the answer ({line}). Invite the reader to try before swiping and to "
        f"say whether they found it. Do not put the answer in the caption. " + _E4_TALK)
