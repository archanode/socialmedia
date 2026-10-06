"""
Gin Rummy Super's image strategy: WHICH template each image post uses, and
building it.

OPERATOR, 2026-10-06: "you constantly do the same concept of an image post ...
i want you to build a strategy and tactics for 6 different image post templates
... and alternate between different image posts", then "add to the templates
carousels, tag posts as well". The strategy itself -- templates, weekly
targets, content banks -- lives in the asset record under `image_templates`;
this module is the rotation that reads it and the builder that turns one
choice into slides.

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
`phone_in_hand`, the old concept, which stays on the vendor lane and is capped by
its target. Carousels take only FEED slots and publish to Instagram only.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import pathlib
import subprocess
from typing import Any

from generation import compliance

REPO = pathlib.Path(__file__).resolve().parent.parent
PREFIX = "tpl"
HISTORY_DAYS = 14
TERMINAL_UNUSED = ("cancelled", "declined", "discarded")

#: The region each template HASHES for the duplicate gate, on the 1080x1350
#: render, at `qa_gates.PHASH_TEMPLATE_HASH_SIZE`. A drawn template is the same
#: layout every time; hashing the whole frame measures the layout and refuses
#: distinct posts as duplicates (13 of 780 puzzle pairs at 256 bits, measured
#: 2026-10-06), while the region that CHANGES separates them (0 of 780, closest
#: 6, a re-encode 2). `tests/test_grs_image_lane.py` measures every bank entry.
PHASH_REGION: dict[str, tuple[int, int, int, int]] = {
    "hand_puzzle": (60, 420, 1020, 1120),
    "puzzle_carousel": (60, 420, 1020, 1120),
}
TEXT_REGION = (0, 0, 1080, 1150)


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

    if template in ("hand_puzzle", "puzzle_carousel"):
        return template, str(item_id)          # the seed: a new puzzle per item
    if template == "phone_in_hand":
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


# --------------------------------------------------------------------------- building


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
    )
    return out


def _crop(still: pathlib.Path, box: tuple[int, int, int, int], out: pathlib.Path) -> pathlib.Path:
    from PIL import Image

    Image.open(still).convert("RGB").crop(box).save(out, quality=95)
    return out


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
    from generation.gin_rules import discard_puzzle

    cfg = config(asset_slug) or {}
    work.mkdir(parents=True, exist_ok=True)
    story = str(content_format or "").lower().startswith("story")
    slides: list[pathlib.Path] = []
    extra: dict[str, Any] = {}

    if template in ("hand_puzzle", "puzzle_carousel"):
        puzzle = discard_puzzle(int(key))
        loose = len(puzzle.hand) + 1 - 1 - sum(len(m) for m in puzzle.melds_after)
        extra["puzzle_answer"] = puzzle.plain_explanation()
        extra["puzzle_options"] = [puzzle.answer.spoken(), puzzle.runner_up.spoken()]
        if template == "hand_puzzle":
            hook = "You're one card from gin. Which one goes?" if loose == 1 else "Which card do you throw?"
            slides.append(T.render_hand_puzzle(kit, puzzle, work / "s1.jpg", hook=hook))
            describe = (
                f"A drawn gin rummy hand on a green table: ten cards held plus the card just drawn "
                f"({puzzle.drawn.spoken()}), under the question \"{hook}\". The answer is NOT on the "
                f"image and must NOT appear or be hinted in the caption. Invite people to call their "
                f"discard in the comments, for example: \"{extra['puzzle_options'][0]}, or the "
                f"{extra['puzzle_options'][1]}?\" -- name both, never say which is right, and ask for "
                f"her reasoning rather than a one-word answer. Do "
                f"not say how close the hand is to gin or how much deadwood it holds."
            )
        else:
            hook = "Which card goes? Answer on the next slide."
            slides.append(T.render_hand_puzzle(kit, puzzle, work / "s1.jpg", hook=hook))
            slides.append(T.render_puzzle_answer(kit, puzzle, work / "s2.jpg", page=2, pages=3))
            slides.append(T.render_text_slide(
                kit, {"kicker": "WHY IT WORKS", "headline": "Keep the melds, drop the loner.",
                      "body": puzzle.plain_explanation(), "cta": "Did you get it?"},
                work / "s3.jpg", page=3, pages=3))
            describe = (
                "A three-slide carousel. Slide 1: a drawn gin rummy hand and the question "
                "\"Which card goes?\". Slide 2: the answer, the hand regrouped into its melds. "
                f"Slide 3: why -- {puzzle.plain_explanation()} Ask people to guess before they "
                "swipe and to say in the comments whether they got it."
            )
    elif template == "rule_card":
        e = _entry(cfg, template, key)
        slides.append(T.render_rule_card(kit, e, work / "s1.jpg"))
        describe = (f"A 'Gin Rummy 101' rule card titled \"{e['title']}\": {e['body']} Worked example: "
                    f"{e['example']['text']} {e['example']['result']}. Teach plainly; ask a question about it.")
    elif template == "two_option":
        e = _entry(cfg, template, key)
        slides.append(T.render_two_option(kit, e, work / "s1.jpg"))
        describe = (f"A two-option question card: \"{e['question']}\" A: {e['a']}. B: {e['b']}. "
                    f"Ask which she'd choose and why, in her own words. Never ask her to comment a letter or vote.")
    elif template == "this_or_that":
        e = _entry(cfg, template, key)
        slides.append(T.render_this_or_that(kit, e, work / "s1.jpg"))
        describe = (f"A 'This or that?' card. {e['context']} 1: {e['this']}, or 2: {e['that']}. "
                    f"Ask which one is her, and why. Light and warm. Never ask her to comment a number or vote.")
    elif template == "nemesis":
        e = _entry(cfg, template, key)
        slides.append(T.render_nemesis(kit, e, work / "s1.jpg"))
        describe = (f"A 'nemesis' card: two hands facing off across a green table, \"{e['hook']}\" "
                    f"({e['left']} vs {e['right']}). Ask her about her own nemesis -- who they are "
                    f"to her and what makes them so hard to beat. Never ask her to tag anyone.")
    elif template == "who_taught":
        e = _entry(cfg, template, key)
        slides.append(T.render_who_taught(kit, e, work / "s1.jpg"))
        describe = (f"A warm, text-led card: \"{e['hook']}\" {e.get('sub', '')} Ask her to tell the story "
                    f"of who taught her. Never ask her to tag anyone. The post is about the memory, not the sell.")
    elif template == "room_ladder":
        e = _entry(cfg, template, key)
        slides.append(T.render_room_ladder(kit, e, work / "s1.jpg"))
        describe = (f"The fifteen Gin Rummy Super rooms drawn as a ladder, Amateur at the bottom and Legend "
                    f"at the top, with {', '.join(e.get('highlight', []))} highlighted, under \"{e['hook']}\". "
                    f"Ask where she is on the ladder and where she's headed. Never imply money or luck; rooms are about skill.")
    elif template == "moment":
        e = _entry(cfg, template, key)
        frame = _frame(asset_slug, e["file"], float(e["t"]), work / "frame.png")
        slides.append(T.render_moment(kit, frame, e, work / "s1.jpg"))
        describe = f"A real frame from a Gin Rummy Super hand, framed: \"{e['headline']}\" {e.get('sub', '')}"
    elif template == "minigame":
        e = _entry(cfg, template, key)
        frame = _frame(asset_slug, e["file"], float(e["t"]), work / "frame.png")
        slides.append(T.render_minigame(kit, frame, e, work / "s1.jpg"))
        describe = (f"A real frame of the {e['name']} bonus in Gin Rummy Super, shown before anything is "
                    f"revealed: \"{e['headline']}\" {e.get('sub', '')} Describe the feature; never mention "
                    f"luck, prizes, amounts or winning.")
    elif template == "teach_carousel":
        e = _entry(cfg, template, key)
        n = len(e["slides"])
        for i, s in enumerate(e["slides"], 1):
            slides.append(T.render_text_slide(kit, s, work / f"s{i}.jpg", page=i, pages=n))
        describe = (f"A {n}-slide teaching carousel. " + " | ".join(
            f"Slide {i}: {s['headline']} -- {s.get('body', '')}" for i, s in enumerate(e["slides"], 1))
            + " Invite people to swipe and to try it in their next hand.")
    elif template == "minigame_carousel":
        games = list(cfg.get("minigames") or [])
        n = len(games) + 1
        slides.append(T.render_text_slide(
            kit, {"kicker": "BETWEEN HANDS", "headline": "Little extras in Gin Rummy Super",
                  "body": "Free to play, between your hands. Swipe to see them."}, work / "s1.jpg", page=1, pages=n))
        for i, g in enumerate(games, 2):
            frame = _frame(asset_slug, g["file"], float(g["t"]), work / f"frame{i}.png")
            slides.append(T.render_minigame(kit, frame, g, work / f"s{i}.jpg", page=i, pages=n))
        describe = ("A carousel touring the free bonus features between hands: "
                    + ", ".join(g["name"] for g in games)
                    + ". Each is shown before anything is revealed. Describe the features; never mention "
                      "luck, prizes, amounts or winning.")
    else:
        raise ValueError(f"{template} is not a drawn template")

    region = PHASH_REGION.get(template, TEXT_REGION)
    stills = tuple(_crop(s, region, work / f"phash-{s.stem}.jpg") for s in slides)
    if story:
        if len(slides) > 1:
            raise ValueError("a Story cannot carry a carousel")
        slides = [T.as_story(kit, slides[0], work / "story.jpg")]
    return Built(template, key, tuple(slides), stills, describe, extra)
