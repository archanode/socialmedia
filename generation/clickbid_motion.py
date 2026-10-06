"""
ClickBid's motion-graphics explainer engine -- the asset's default video lane.

OPERATOR, 2026-10-06: "generate for me 15 different variations of this [a
navy/gold motion explainer: hook -> add the pass -> hit goals -> watch it stack
up -> end card], in different styles, with hooks, with different variants and
this will be the new format for clickbid video posts".

WHAT IT IS. A declarative scene/keyframe renderer. Every variation is DATA in
`config/assets/clickbid.yaml` under `video_motion.variations` (id, hook, scenes,
widgets with their own timings); this module only knows how to draw the
widget vocabulary below, frame by frame, with Pillow, and pipe the frames to
ffmpeg (H.264 yuv420p + a silent AAC track). A new variation is a YAML edit,
never a code change.

WHAT IT GUARANTEES, and where each guarantee lives:

* DETERMINISM. The same variation renders the same frames: particles are
  seeded from the variation id, nothing reads the clock. A rebuilt item is the
  post that was approved, not a new one.
* THE DISCLAIMER RULE (operator decision 2026-10-06, recorded in
  `never_say.visual_bans`). A variation that shows ANY "$" figure carries
  `video_motion.disclaimer` on its end card, legible, for at least
  `DISCLAIMER_MIN_S`. Not left to the YAML author: `finalize_scenes` APPENDS it
  when it is missing, and `validate_variation` refuses a variation whose end
  card cannot hold it that long.
* SMALL ILLUSTRATIVE FIGURES ONLY. Every "$" amount on screen is <=
  `video_motion.max_figure_usd` (10.00, the operator's reference balance) and
  is never tied to a time unit. Refused by `validate_variation`, which also
  runs every on-screen word through the asset's compliance term lists -- the
  same lists the caption gets, because pixels are content too
  (`grs_cut._require_clean_on_screen`'s lesson).
* SAFE ZONES. Every content element's box is recorded per frame and checked
  against the Reels safe area (top 210, bottom 320, right 120). A render that
  would put words under the platform UI raises rather than ships.

NOT A SCREEN CAPTURE. The wallet-pass card here is a stylised illustration of
the pass, drawn from the brand kit; the operator's 2026-10-06 decision is what
permits it (see `creative_treatment.motion_lane` in the asset record).
"""

from __future__ import annotations

import copy
import dataclasses
import datetime as dt
import functools
import hashlib
import json
import math
import pathlib
import random
import re
import subprocess
import time
from typing import Any, Iterable, Sequence

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from generation import compliance

REPO = pathlib.Path(__file__).resolve().parent.parent
BRAND_DIR = REPO / "config" / "assets" / "brand" / "clickbid"

W, H, FPS = 1080, 1920, 30

#: Reels/IG/FB safe area for anything a viewer must read. Top 210 and bottom
#: 320 are the platform chrome (caption, buttons, progress bar); the right 120
#: is the action rail. Left gets the playbook's 5%.
SAFE_LEFT, SAFE_TOP, SAFE_RIGHT, SAFE_BOTTOM = 60, 210, W - 120, H - 320
#: Content column: centred on the frame, as wide as the right rail allows.
CX = W // 2
COL_W = 2 * (SAFE_RIGHT - CX)  # 840

#: Operator decision 2026-10-06: the disclaimer stays up at least this long.
DISCLAIMER_MIN_S = 2.5
FADE_IN_S = 0.35
EXIT_S = 0.3

JOB_TYPE = "clickbid_motion"
PREFIX = "mv"
HISTORY_DAYS = 60
TERMINAL_UNUSED = ("cancelled", "declined", "discarded")
STORY_FORMATS = frozenset({"story_video"})
STORY_MIN_S, STORY_MAX_S = 9.0, 12.0
FULL_MIN_S, FULL_MAX_S = 9.0, 40.0

#: A time unit beside a figure ("$5 a day", "per week", "up to $10") is an
#: earnings claim in every form -- never_say.income_and_earnings, rule 1. This
#: is the PATTERN half the term list cannot express.
TIME_UNIT_RE = re.compile(
    r"\b(?:a|per|each|every)\s+(?:day|week|month|year|hour|night|morning)\b"
    r"|\b(?:daily|weekly|monthly|yearly|hourly)\b|/\s?(?:day|week|wk|month|mo|hr|hour)\b"
    r"|\bup\s+to\b",
    re.IGNORECASE,
)
MONEY_RE = re.compile(r"\$\s?(\d+(?:[.,]\d+)?)")


class MotionUnavailable(RuntimeError):
    """The asset has no usable `video_motion` block, or a variation is invalid."""


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


def config(asset_slug: str) -> dict[str, Any] | None:
    try:
        block = compliance.load_asset_record(asset_slug).get("video_motion")
    except Exception:  # noqa: BLE001 -- no record, no lane
        return None
    return block if isinstance(block, dict) else None


def handles(asset_slug: str, kind: str) -> bool:
    """True when this asset's `kind` items render through the motion engine."""
    if kind != "video":
        return False
    cfg = config(asset_slug)
    return bool(cfg) and bool(cfg.get("enabled", True)) and bool(cfg.get("variations"))


def variations(asset_slug: str) -> list[dict[str, Any]]:
    cfg = config(asset_slug)
    if not cfg:
        raise MotionUnavailable(f"{asset_slug} has no video_motion block")
    return list(cfg.get("variations") or [])


def variation(asset_slug: str, vid: str) -> dict[str, Any]:
    for v in variations(asset_slug):
        if v.get("id") == vid:
            return v
    raise MotionUnavailable(f"{asset_slug} has no motion variation {vid!r}")


def template_id(vid: str, style: str | None = None) -> str:
    """`mv:V07`, or `mv:V07:light_clean` for a repeat drawn in another style."""
    return f"{PREFIX}:{vid}" + (f":{style}" if style else "")


def parse_template_id(value: str | None) -> str | None:
    parts = str(value or "").split(":")
    if len(parts) in (2, 3) and parts[0] == PREFIX and parts[1]:
        return parts[1]
    return None


def parse_style(value: str | None) -> str | None:
    parts = str(value or "").split(":")
    if len(parts) == 3 and parts[0] == PREFIX and parts[2] in STYLES:
        return parts[2]
    return None


def with_style(v: dict[str, Any], style: str | None) -> dict[str, Any]:
    return dict(v, style=style) if style else v


#: The order a REPEATED variation cycles through other looks. A deterministic
#: render of the same variation is the same pixels, and the phash gate (40
#: posts deep) rightly refuses a post it has already seen -- with fifteen
#: variations and ~2 posts a day, every repeat would land inside that window.
#: Alternating light and dark grounds inverts the luminance structure phash
#: reads, so a repeat is a visibly different post (measured in
#: tests/test_clickbid_motion.py), while the words and the mechanic stay the
#: approved ones.
REPEAT_STYLES = ("light_clean", "bold_block", "navy_gold", "kinetic", "phone_mockup")


def repeat_style(v: dict[str, Any], uses: int) -> str | None:
    """None for a first use; otherwise the n-th alternate look."""
    if uses <= 0:
        return None
    alternates = [s for s in REPEAT_STYLES if s != v["style"]]
    return alternates[(uses - 1) % len(alternates)]


def repo_data_path(rel: str | pathlib.Path) -> pathlib.Path:
    """
    A data file named relative to the repo root.

    `creatives/` is the operator's drop box and is not in git, so a worktree
    checkout does not have it; the main checkout does. Production runs from the
    main checkout, where the first candidate is the answer.
    """
    rel = pathlib.Path(rel)
    if rel.is_absolute():
        return rel
    candidates = [REPO / rel]
    if REPO.parent.name == "worktrees":
        candidates.append(REPO.parents[2] / rel)
    for c in candidates:
        if c.exists():
            return c
    # Not there yet (an output dir): put it where its top-level folder lives.
    for root, c in zip([REPO, *REPO.parents[2:3]], candidates):
        if (root / rel.parts[0]).is_dir():
            return c
    return candidates[0]


# ---------------------------------------------------------------------------
# Timeline: scenes, story cuts, the auto-appended disclaimer and fine print
# ---------------------------------------------------------------------------


def _walk_texts(node: Any) -> Iterable[str]:
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for k, v in node.items():
            if k in {"type", "fx", "icon", "clip", "theme", "screen", "anchor", "valign", "align", "style"}:
                continue
            yield from _walk_texts(v)
    elif isinstance(node, (list, tuple)):
        for v in node:
            yield from _walk_texts(v)


def _widget_texts(w: dict[str, Any], cfg: dict[str, Any]) -> list[str]:
    kind = w.get("type")
    if kind == "disclaimer":
        return [str(cfg.get("disclaimer") or "")]
    if kind == "fineprint":
        return [str(cfg.get("fine_print") or "")]
    if kind == "pass_card":
        out = [str(w.get("label") or "EARNED SO FAR"), "ClickBid", "WALLET PASS"]
        for key in ("from", "to"):
            if w.get(key) is not None:
                out.append(f"${float(w[key]):.2f}")
        return out
    if kind == "phone":
        out = ["9:41"]
        if w.get("screen", "lock") == "lock":
            out += ["ClickBid", "EARNED SO FAR"]
            for key in ("from", "to"):
                if w.get(key) is not None:
                    out.append(f"${float(w[key]):.2f}")
        if w.get("note"):
            out.append(str(w["note"]))
        return out
    if kind == "checklist":
        out = [str(r.get("text") if isinstance(r, dict) else r) for r in w.get("rows", [])]
        if w.get("badge", "+pts"):
            out.append(str(w.get("badge", "+pts")))
        return out
    if kind == "timeline":
        out = []
        for r in w.get("rows", []):
            out += [str(r.get("time", "")), str(r.get("text", "")), str(r.get("badge", "") or "")]
        return [o for o in out if o]
    return [t for t in _walk_texts({k: v for k, v in w.items() if k not in {"at", "size", "h", "interval"}}) if t]


def scene_texts(scene: dict[str, Any], cfg: dict[str, Any]) -> list[str]:
    out: list[str] = []
    if scene.get("type") == "stock":
        out += [str(scene.get("text") or ""), str(scene.get("sub") or "")]
    for w in scene.get("widgets", []) or []:
        out += _widget_texts(w, cfg)
    return [t for t in out if t]


def shows_money(scenes: Sequence[dict[str, Any]], cfg: dict[str, Any]) -> bool:
    return any("$" in t for s in scenes for t in scene_texts(s, cfg))


def finalize_scenes(scenes: Sequence[dict[str, Any]], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    """
    The scenes as rendered: the fine print always on the end card, and the
    disclaimer on it whenever any "$" figure appears anywhere in the cut.

    APPENDED HERE rather than trusted to the YAML, because the rule is the
    operator's and a new variation added by someone who did not read it must
    still carry it.
    """
    out = [copy.deepcopy(s) for s in scenes]
    if not out:
        return out
    last = out[-1]
    widgets = last.setdefault("widgets", [])
    kinds = {w.get("type") for w in widgets}
    if shows_money(out, cfg) and "disclaimer" not in kinds:
        widgets.append({"type": "disclaimer", "at": 0.2, "anchor": "footer"})
    if "fineprint" not in kinds:
        widgets.append({"type": "fineprint", "at": 0.2, "anchor": "footer"})
    return out


@dataclasses.dataclass(frozen=True)
class Slot:
    start: float       # seconds into the cut
    dur: float         # seconds on screen
    scale: float       # dur / authored dur (story cuts compress time)
    scene: dict[str, Any]
    prev_theme: str


def is_story_capable(v: dict[str, Any]) -> bool:
    if v.get("story"):
        return True
    return STORY_MIN_S <= sum(float(s["dur"]) for s in v["scenes"]) <= STORY_MAX_S


def timeline(v: dict[str, Any], cfg: dict[str, Any], *, story: bool = False) -> list[Slot]:
    scenes = list(v["scenes"])
    picks: list[tuple[dict[str, Any], float]]
    full = sum(float(s["dur"]) for s in scenes)
    if story and v.get("story"):
        picks = []
        for entry in v["story"]:
            sc = scenes[int(entry["scene"])]
            picks.append((sc, float(entry.get("dur", sc["dur"]))))
    elif story and not (STORY_MIN_S <= full <= STORY_MAX_S):
        raise MotionUnavailable(f"{v.get('id')} has no story cut")
    else:
        picks = [(s, float(s["dur"])) for s in scenes]
    finalized = finalize_scenes([p[0] for p in picks], cfg)
    slots, t, prev = [], 0.0, "base"
    for sc, (orig, dur) in zip(finalized, picks):
        slots.append(Slot(t, dur, dur / float(orig["dur"]), sc, prev))
        t += dur
        prev = sc.get("theme", "base")
    return slots


def duration(v: dict[str, Any], cfg: dict[str, Any], *, story: bool = False) -> float:
    return sum(s.dur for s in timeline(v, cfg, story=story))


def on_screen_text(v: dict[str, Any], cfg: dict[str, Any], *, story: bool = False) -> list[str]:
    return [t for s in timeline(v, cfg, story=story) for t in scene_texts(s.scene, cfg)]


def disclaimer_seconds(v: dict[str, Any], cfg: dict[str, Any], *, story: bool = False) -> float:
    """Longest unbroken time the disclaimer is legible, in real seconds."""
    best = 0.0
    for s in timeline(v, cfg, story=story):
        for w in s.scene.get("widgets", []):
            if w.get("type") == "disclaimer":
                authored = float(s.scene["dur"])
                visible = (authored - float(w.get("at", 0)) - FADE_IN_S - EXIT_S) * s.scale
                best = max(best, visible)
    return best


def _blocked_terms(asset_slug: str) -> list[tuple[str, re.Pattern[str]]]:
    rules = compliance.load_compliance_rules(asset_slug)
    return [(t, compliance.term_pattern(t)) for t in (*rules.deny_terms, *rules.review_terms)]


def validate_variation(v: dict[str, Any], cfg: dict[str, Any], asset_slug: str = "clickbid") -> list[str]:
    """Every reason this variation may not ship. Empty means clean."""
    problems: list[str] = []
    vid = v.get("id", "?")
    for key in ("id", "slug", "style", "description", "hook", "scenes"):
        if not v.get(key):
            problems.append(f"{vid}: missing {key}")
    if problems:
        return problems
    if v["style"] not in STYLES:
        problems.append(f"{vid}: unknown style {v['style']!r}")
    for i, s in enumerate(v["scenes"]):
        if s.get("type", "card") not in ("card", "stock"):
            problems.append(f"{vid}: scene {i} has unknown type {s.get('type')!r}")
        for w in s.get("widgets", []) or []:
            if w.get("type") not in WIDGETS:
                problems.append(f"{vid}: scene {i} has unknown widget {w.get('type')!r}")
    terms = _blocked_terms(asset_slug)
    max_fig = float(cfg.get("max_figure_usd", 10.0))
    cuts = [False] + ([True] if is_story_capable(v) else [])
    for story in cuts:
        label = f"{vid}{' story' if story else ''}"
        try:
            total = duration(v, cfg, story=story)
            texts = on_screen_text(v, cfg, story=story)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{label}: {exc}")
            continue
        lo, hi = (STORY_MIN_S, STORY_MAX_S) if story else (FULL_MIN_S, FULL_MAX_S)
        if not lo - 1e-6 <= total <= hi + 1e-6:
            problems.append(f"{label}: duration {total:.1f}s outside {lo}-{hi}s")
        for text in texts:
            for term, pat in terms:
                m = pat.search(text)
                if m:
                    problems.append(f"{label}: on-screen {text!r} names blocked term {term!r}")
            for m in MONEY_RE.finditer(text):
                if float(m.group(1).replace(",", "")) > max_fig + 1e-9:
                    problems.append(f"{label}: figure {m.group(0)!r} exceeds ${max_fig:.2f}")
            if TIME_UNIT_RE.search(text) and ("$" in text or any("$" in t for t in texts)):
                problems.append(f"{label}: {text!r} puts a time unit in a cut that shows a figure")
        if any("$" in t for t in texts):
            if str(cfg.get("disclaimer")) not in texts:
                problems.append(f"{label}: shows a $ figure without the disclaimer")
            secs = disclaimer_seconds(v, cfg, story=story)
            if secs < DISCLAIMER_MIN_S:
                problems.append(f"{label}: disclaimer legible {secs:.2f}s < {DISCLAIMER_MIN_S}s")
        if str(cfg.get("fine_print")) not in texts:
            problems.append(f"{label}: missing the 18+ fine print")
        try:
            for slot in timeline(v, cfg, story=story):
                _layout(slot.scene, STYLES.get(v["style"], STYLES["navy_gold"]), cfg)
        except Exception as exc:  # noqa: BLE001
            problems.append(f"{label}: layout: {exc}")
    return problems


# ---------------------------------------------------------------------------
# Styles
# ---------------------------------------------------------------------------


def _rgb(hexs: str, a: int = 255) -> tuple[int, int, int, int]:
    hexs = hexs.lstrip("#")
    return (int(hexs[0:2], 16), int(hexs[2:4], 16), int(hexs[4:6], 16), a)


#: Brand palette (config/assets/brand/clickbid/brand.yaml) arranged per look.
#: `alt` is the palette of a scene with `theme: alt` -- the colour-block panels.
STYLES: dict[str, dict[str, Any]] = {
    # The operator's reference: navy ground, gold accents, glass cards.
    "navy_gold": {
        "bg": ("#0A0F24", "#18224A"), "glow": "#25336E", "particles": "coins", "coin_alpha": 0.55,
        "text": "#F5F1E8", "accent": "#FFC53D", "on_accent": "#14101F", "muted": "#AEB4D0",
        "card": "#111833", "card_alpha": 225, "border": "#2C3766", "success": "#3DDC84",
        "accent_mode": "color", "logo": "logo.png",
    },
    # Light / clean: cream ground, ink type, gold as a highlighter bar.
    "light_clean": {
        "bg": ("#FBF8F1", "#EFE8D8"), "glow": "#FFFFFF", "particles": "coins", "coin_alpha": 0.30,
        "text": "#14101F", "accent": "#FFC53D", "on_accent": "#14101F", "muted": "#5E5873",
        "card": "#FFFFFF", "card_alpha": 245, "border": "#E2D9C4", "success": "#178A4C",
        "accent_mode": "bar", "logo": "logo-on-light.png",
    },
    # Bold colour blocks: ink scenes alternating with full-bleed gold panels.
    "bold_block": {
        "bg": ("#14101F", "#14101F"), "glow": "#14101F", "particles": "none", "coin_alpha": 0.0,
        "text": "#F5F1E8", "accent": "#FFC53D", "on_accent": "#14101F", "muted": "#B9B1CF",
        "card": "#262040", "card_alpha": 255, "border": "#3B3260", "success": "#3DDC84",
        "accent_mode": "color", "logo": "logo.png",
        "alt": {
            "bg": ("#FFC53D", "#FFC53D"), "text": "#14101F", "accent": "#14101F",
            "on_accent": "#FFC53D", "muted": "#3A2E10", "card": "#FFE08A", "card_alpha": 255,
            "border": "#14101F", "success": "#0E6B38", "accent_mode": "color", "logo": "logo-mono-ink.png",
        },
    },
    # Phone mockup: the brand's own purple-ink ground with a drawn phone.
    "phone_mockup": {
        "bg": ("#120E1D", "#2A2148"), "glow": "#3C2F6B", "particles": "coins", "coin_alpha": 0.40,
        "text": "#F5F1E8", "accent": "#FFC53D", "on_accent": "#14101F", "muted": "#B3AACB",
        "card": "#1E1830", "card_alpha": 235, "border": "#3A3160", "success": "#3DDC84",
        "accent_mode": "color", "logo": "logo.png",
    },
    # Kinetic typography: near-black, a dot grid, type does all the work.
    "kinetic": {
        "bg": ("#0B0910", "#0B0910"), "glow": "#1A1430", "particles": "dots", "coin_alpha": 0.0,
        "text": "#FFFFFF", "accent": "#FFC53D", "on_accent": "#0B0910", "muted": "#9C93B5",
        "card": "#1A1626", "card_alpha": 255, "border": "#2E2842", "success": "#3DDC84",
        "accent_mode": "color", "logo": "logo.png",
    },
}


def _palette(style: dict[str, Any], theme: str) -> dict[str, Any]:
    if theme == "alt" and "alt" in style:
        merged = dict(style)
        merged.update(style["alt"])
        return merged
    return style


# ---------------------------------------------------------------------------
# Drawing primitives (all cached: per-frame work is pastes)
# ---------------------------------------------------------------------------

FONTS = {
    "head": BRAND_DIR / "fonts" / "headline.ttf",
    "body": BRAND_DIR / "fonts" / "body.ttf",
    "semi": BRAND_DIR / "fonts" / "body-semibold.ttf",
}


@functools.lru_cache(maxsize=256)
def _font(key: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(FONTS[key]), size)


def _wrap(text: str, font: ImageFont.FreeTypeFont, max_w: int, tracking: float = 0) -> list[str]:
    lines: list[str] = []
    for para in text.split("\n"):
        words, cur = para.split(), ""
        for word in words:
            trial = f"{cur} {word}".strip()
            if _text_w(trial, font, tracking) <= max_w or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        lines.append(cur)
    return lines


def _text_w(text: str, font: ImageFont.FreeTypeFont, tracking: float = 0) -> float:
    return font.getlength(text) + tracking * max(0, len(text) - 1)


class TextOverflow(ValueError):
    """Text that cannot fit its column even at the smallest allowed size."""


@functools.lru_cache(maxsize=2048)
def text_sprite(
    text: str, font_key: str, size: int, color: tuple[int, ...], max_w: int = COL_W,
    max_lines: int = 3, align: str = "center", tracking: float = 0.0, min_size: int = 0,
    line_gap: float = 1.12, reveal: int = -1,
) -> Image.Image:
    """
    Wrapped, shrink-to-fit text as an RGBA sprite. Never wider than `max_w`.

    Shrinks in 4% steps until every line fits and there are at most
    `max_lines`; below `min_size` (default 60% of `size`) it raises rather than
    render type nobody can read -- an overflow is a layout bug, not a render.
    """
    floor = min_size or max(18, int(size * 0.6))
    s = size
    while True:
        font = _font(font_key, s)
        lines = _wrap(text, font, max_w, tracking * s)
        widest = max(_text_w(l, font, tracking * s) for l in lines)
        if widest <= max_w - 4 and len(lines) <= max_lines:
            break
        s = int(s * 0.96)
        if s < floor:
            raise TextOverflow(f"{text!r} does not fit {max_w}px in {max_lines} lines at >= {floor}px")
    ascent, descent = font.getmetrics()
    lh = int(s * line_gap)
    height = lh * (len(lines) - 1) + ascent + descent
    width = int(math.ceil(widest)) + 4
    img = Image.new("RGBA", (width, height + 4), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    budget = reveal if reveal >= 0 else 10**9
    for i, line in enumerate(lines):
        lw = _text_w(line, font, tracking * s)
        full_line = line
        line = line[: max(0, budget)]
        budget -= len(full_line) + 1
        x = {"center": (width - lw) / 2, "left": 0, "right": width - lw}[align]
        if not line:
            continue
        y = i * lh
        if tracking:
            for ch in line:
                d.text((x, y), ch, font=font, fill=color)
                x += font.getlength(ch) + tracking * s
        else:
            d.text((x, y), line, font=font, fill=color)
    return img


def _ss_rounded(size: tuple[int, int], radius: int, fill, outline=None, width: int = 0, ss: int = 3) -> Image.Image:
    """An antialiased rounded rectangle sprite (drawn at 3x, downsampled)."""
    w, h = size
    big = Image.new("RGBA", (w * ss, h * ss), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    d.rounded_rectangle((0, 0, w * ss - 1, h * ss - 1), radius=radius * ss, fill=fill,
                        outline=outline, width=width * ss)
    return big.resize((w, h), Image.LANCZOS)


@functools.lru_cache(maxsize=256)
def rounded(size: tuple[int, int], radius: int, fill: tuple, outline: tuple | None = None, width: int = 0) -> Image.Image:
    return _ss_rounded(size, radius, fill, outline, width)


@functools.lru_cache(maxsize=64)
def glow(size: tuple[int, int], radius: int, color: tuple, blur: int) -> Image.Image:
    pad = blur * 3
    base = Image.new("RGBA", (size[0] + 2 * pad, size[1] + 2 * pad), (0, 0, 0, 0))
    base.paste(_ss_rounded(size, radius, color), (pad, pad))
    return base.filter(ImageFilter.GaussianBlur(blur))


@functools.lru_cache(maxsize=64)
def coin_sprite(d: int) -> Image.Image:
    ss = 3
    big = Image.new("RGBA", (d * ss, d * ss), (0, 0, 0, 0))
    g = ImageDraw.Draw(big)
    D = d * ss
    g.ellipse((0, 0, D - 1, D - 1), fill=_rgb("#B8862A"))
    g.ellipse((D * 0.08, D * 0.08, D * 0.92, D * 0.92), fill=_rgb("#D9A43A"))
    font = _font("head", max(8, int(D * 0.62)))
    tw = font.getlength("$")
    asc, desc = font.getmetrics()
    g.text(((D - tw) / 2, (D - asc - desc) / 2 + D * 0.02), "$", font=font, fill=_rgb("#7A5514"))
    return big.resize((d, d), Image.LANCZOS)


@functools.lru_cache(maxsize=128)
def icon_sprite(name: str, size: int, color: tuple) -> Image.Image:
    """Line icons, drawn at 4x for antialiasing. A small closed vocabulary."""
    ss = 4
    S = size * ss
    img = Image.new("RGBA", (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    lw = max(2, int(S * 0.085))
    c = color
    if name == "download":
        d.line((S * .5, S * .12, S * .5, S * .62), fill=c, width=lw)
        d.line((S * .28, S * .42, S * .5, S * .64, S * .72, S * .42), fill=c, width=lw, joint="curve")
        d.line((S * .15, S * .7, S * .15, S * .86, S * .85, S * .86, S * .85, S * .7), fill=c, width=lw, joint="curve")
    elif name == "trend":
        d.line((S * .1, S * .78, S * .38, S * .5, S * .56, S * .64, S * .88, S * .3), fill=c, width=lw, joint="curve")
        d.line((S * .66, S * .3, S * .88, S * .3, S * .88, S * .52), fill=c, width=lw, joint="curve")
    elif name == "flag":
        d.line((S * .22, S * .1, S * .22, S * .9), fill=c, width=lw)
        d.polygon([(S * .22, S * .14), (S * .82, S * .14), (S * .66, S * .32), (S * .82, S * .5), (S * .22, S * .5)], outline=c, width=lw)
    elif name == "check":
        d.ellipse((S * .06, S * .06, S * .94, S * .94), outline=c, width=lw)
        d.line((S * .28, S * .52, S * .44, S * .68, S * .74, S * .36), fill=c, width=lw, joint="curve")
    elif name == "tick":
        d.line((S * .12, S * .55, S * .4, S * .82, S * .9, S * .2), fill=c, width=int(lw * 1.4), joint="curve")
    elif name == "cross":
        d.line((S * .2, S * .2, S * .8, S * .8), fill=c, width=int(lw * 1.3))
        d.line((S * .8, S * .2, S * .2, S * .8), fill=c, width=int(lw * 1.3))
    elif name == "phone":
        d.rounded_rectangle((S * .26, S * .06, S * .74, S * .94), radius=S * .1, outline=c, width=lw)
        d.ellipse((S * .46, S * .8, S * .54, S * .88), fill=c)
    elif name == "question":
        d.ellipse((S * .06, S * .06, S * .94, S * .94), outline=c, width=lw)
        font = _font("head", int(S * .6))
        tw = font.getlength("?")
        asc, desc = font.getmetrics()
        d.text(((S - tw) / 2, (S - asc - desc) / 2), "?", font=font, fill=c)
    elif name == "wallet":
        d.rounded_rectangle((S * .08, S * .24, S * .92, S * .84), radius=S * .1, outline=c, width=lw)
        d.line((S * .2, S * .24, S * .7, S * .1, S * .76, S * .24), fill=c, width=lw, joint="curve")
        d.rounded_rectangle((S * .6, S * .44, S * .92, S * .64), radius=S * .05, outline=c, width=lw)
    elif name == "clock":
        d.ellipse((S * .06, S * .06, S * .94, S * .94), outline=c, width=lw)
        d.line((S * .5, S * .22, S * .5, S * .5, S * .7, S * .62), fill=c, width=lw, joint="curve")
    elif name == "star":
        pts = []
        for k in range(10):
            r = S * (.44 if k % 2 == 0 else .19)
            a = -math.pi / 2 + k * math.pi / 5
            pts.append((S / 2 + r * math.cos(a), S / 2 + r * math.sin(a)))
        d.polygon(pts, outline=c, width=lw)
    else:  # dot
        d.ellipse((S * .3, S * .3, S * .7, S * .7), fill=c)
    return img.resize((size, size), Image.LANCZOS)


_alpha_cache: dict[tuple[int, int], tuple[Image.Image, Image.Image]] = {}
_alpha_bytes = 0
#: The machine this runs on is memory-constrained; faded copies are cheap to redo.
ALPHA_CACHE_BYTES = 300 * 1024 * 1024


def _faded(sprite: Image.Image, q: int) -> Image.Image:
    out = sprite.copy()
    out.putalpha(out.getchannel("A").point(lambda v, f=q / 32: int(v * f)))
    return out


def _with_opacity(sprite: Image.Image, opacity: float, *, cache: bool = True) -> Image.Image:
    """
    `sprite` at `opacity`, quantised to 1/32. Cached only for the long-lived
    (lru-cached) sprites: the cache holds the sprite itself and checks identity,
    because an `id()` of a freed temporary is reused and would hand back
    somebody else's pixels -- measured, a CTA frame drew a stretched glow.
    """
    if opacity >= 0.995:
        return sprite
    q = max(0, min(32, int(round(opacity * 32))))
    if not cache:
        return _faded(sprite, q)
    key = (id(sprite), q)
    hit = _alpha_cache.get(key)
    if hit is not None and hit[0] is sprite:
        return hit[1]
    global _alpha_bytes
    if _alpha_bytes > ALPHA_CACHE_BYTES:
        _alpha_cache.clear()
        _alpha_bytes = 0
    faded = _faded(sprite, q)
    _alpha_cache[key] = (sprite, faded)
    _alpha_bytes += faded.width * faded.height * 4
    return faded


def ease_out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


def ease_in_out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 3 * x * x - 2 * x * x * x


def ease_back(x: float) -> float:
    x = max(0.0, min(1.0, x))
    c1, c3 = 1.9, 2.9
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


class Frame:
    """One frame being drawn, plus the record of where content landed."""

    def __init__(self, base: Image.Image) -> None:
        self.im = base
        self.boxes: list[tuple[str, int, int, int, int]] = []

    def paste(self, sprite: Image.Image, x: float, y: float, opacity: float = 1.0,
              *, name: str | None = None, scale: float = 1.0, cache_off: bool = False) -> None:
        if opacity <= 0.01 or scale <= 0.02:
            return
        temporary = False
        if abs(scale - 1.0) > 0.01:
            nw, nh = max(1, int(sprite.width * scale)), max(1, int(sprite.height * scale))
            x += (sprite.width - nw) / 2
            y += (sprite.height - nh) / 2
            sprite = sprite.resize((nw, nh), Image.BILINEAR)
            temporary = True
        s = _with_opacity(sprite, opacity, cache=not temporary and not cache_off)
        xi, yi = int(round(x)), int(round(y))
        cx0, cy0 = max(0, -xi), max(0, -yi)
        cx1 = min(s.width, self.im.width - xi)
        cy1 = min(s.height, self.im.height - yi)
        if cx1 > cx0 and cy1 > cy0:
            self.im.alpha_composite(s, (xi + cx0, yi + cy0), (cx0, cy0, cx1, cy1))
        if name and opacity > 0.2:
            self.boxes.append((name, xi, yi, xi + sprite.width, yi + sprite.height))


# ---------------------------------------------------------------------------
# Background and particles
# ---------------------------------------------------------------------------


@functools.lru_cache(maxsize=16)
def background(style_name: str, theme: str) -> Image.Image:
    st = _palette(STYLES[style_name], theme)
    top, bottom = _rgb(st["bg"][0]), _rgb(st["bg"][1])
    grad = Image.new("RGBA", (1, 256))
    for i in range(256):
        f = i / 255
        grad.putpixel((0, i), tuple(int(top[k] + (bottom[k] - top[k]) * (0.5 - 0.5 * math.cos(math.pi * f))) for k in range(3)) + (255,))
    im = grad.resize((W, H), Image.BILINEAR)
    if st["bg"][0] != st["bg"][1] or theme != "alt":
        # Transparent pixels carry the glow's own colour, so the blur fades
        # alpha only -- transparent BLACK here greyed the light style's ground.
        gc = _rgb(st["glow"], 120)
        g = Image.new("RGBA", (W, H), gc[:3] + (0,))
        gd = ImageDraw.Draw(g)
        gd.ellipse((W * 0.05, H * 0.28, W * 0.95, H * 0.72), fill=gc)
        g = g.filter(ImageFilter.GaussianBlur(160))
        im.alpha_composite(g)
    if st["particles"] == "dots":
        d = ImageDraw.Draw(im)
        c = _rgb(st["muted"], 38)
        for yy in range(30, H, 60):
            for xx in range(30, W, 60):
                d.ellipse((xx - 2, yy - 2, xx + 2, yy + 2), fill=c)
    return im


@dataclasses.dataclass
class Particle:
    x: float
    y: float
    d: int
    speed: float
    phase: float
    sway: float


def particles_for(vid: str, n: int = 10) -> list[Particle]:
    """Deterministic in the variation id: the same post always drifts the same way."""
    rng = random.Random(int(hashlib.sha256(vid.encode()).hexdigest()[:8], 16))
    out = []
    for i in range(n):
        # Biased to the margins so coins frame the content instead of sitting on it.
        # Margins only: a coin drifting through a line of type reads as a
        # rendering fault (seen on the first contact sheets).
        x = rng.uniform(20, 96) if i % 2 == 0 else rng.uniform(986, 1060)
        y = (i + rng.uniform(0.1, 0.9)) * (H + 120) / n
        out.append(Particle(x, y, rng.choice([34, 40, 48, 56, 64]),
                            rng.uniform(8, 22), rng.uniform(0, 6.28), rng.uniform(6, 18)))
    return out


def draw_particles(frame: Frame, style: dict[str, Any], parts: list[Particle], t: float) -> None:
    if style["particles"] != "coins":
        return
    alpha = style["coin_alpha"]
    for p in parts:
        y = (p.y - p.speed * t) % (H + 120) - 60
        x = p.x + p.sway * math.sin(p.phase + t * 0.6)
        frame.paste(coin_sprite(p.d), x - p.d / 2, y - p.d / 2, alpha)


# ---------------------------------------------------------------------------
# Widgets: measure() gives the height the layout reserves; draw() animates.
# ---------------------------------------------------------------------------


def _col(st: dict[str, Any], key: str, a: int = 255) -> tuple[int, int, int, int]:
    return _rgb(st[key], a)


def _appear(t: float, fx: str = "fade_up") -> tuple[float, float, float]:
    """(opacity, dy, scale) for a widget `t` seconds after its cue."""
    if t < 0:
        return 0.0, 0.0, 1.0
    k = ease_out(t / FADE_IN_S)
    if fx == "pop":
        return min(1.0, t / 0.15), 0.0, 0.6 + 0.4 * ease_back(t / 0.4)
    if fx == "slide_left":
        return k, 0.0, 1.0
    if fx == "none":
        return 1.0, 0.0, 1.0
    if fx == "fade":
        return k, 0.0, 1.0
    return k, 34 * (1 - k), 1.0


def _text_widget_sprite(w: dict[str, Any], st: dict[str, Any]) -> Image.Image:
    kind = w["type"]
    text = str(w.get("text", ""))
    if kind == "title":
        return text_sprite(text, "head", int(w.get("size", 92)), _col(st, "text"), max_lines=int(w.get("lines", 3)))
    if kind == "accent":
        if st["accent_mode"] == "bar":
            return text_sprite(text, "head", int(w.get("size", 84)), _col(st, "on_accent"), max_w=COL_W - 60, max_lines=3)
        return text_sprite(text, "head", int(w.get("size", 84)), _col(st, "accent"), max_lines=3)
    if kind == "sub":
        return text_sprite(text, "semi", int(w.get("size", 42)), _col(st, "muted"), max_lines=3)
    if kind == "label":
        return text_sprite(text.upper(), "semi", int(w.get("size", 34)), _col(st, "accent" if st["accent_mode"] == "color" else "text"),
                           tracking=0.18, max_lines=1)
    if kind == "url":
        return text_sprite(text, "head", int(w.get("size", 46)), _col(st, "text"), max_lines=1)
    raise KeyError(kind)


def _typed(w: dict[str, Any], st: dict[str, Any], n: int) -> Image.Image:
    full = _text_widget_sprite(w, st)
    kind = w["type"]
    color = _col(st, "accent") if kind == "accent" and st["accent_mode"] == "color" else _col(st, "text")
    size = int(w.get("size", 92 if kind == "title" else 84))
    sp = text_sprite(str(w.get("text", "")), "head", size, color, max_lines=int(w.get("lines", 3)), reveal=n)
    return sp if sp.size == full.size else full


def _m_text(w, st, cfg):
    sp = _text_widget_sprite(w, st)
    return sp.height + (36 if (w["type"] == "accent" and st["accent_mode"] == "bar") else 0)


def _d_text(fr: Frame, w, st, cfg, box, t, scene_t):
    x0, y0, bw, bh = box
    sp = _text_widget_sprite(w, st)
    fx = w.get("fx", "fade_up")
    op, dy, sc = _appear(t, fx)
    if t < 0:
        return
    if fx == "type":
        # Typewriter: the full text is wrapped once so nothing reflows; only
        # the first n characters are drawn.
        text = str(w.get("text", ""))
        n = min(len(text), int(t * float(w.get("cps", 24))) + 1)
        if n < len(text):
            sp = _typed(w, st, n)
        fr.paste(sp, CX - sp.width / 2, y0, 1.0, name=w["type"])
        return
    if fx == "words":
        text = str(w.get("text", ""))
        words = text.split()
        n = min(len(words), int(t / float(w.get("word_s", 0.22))) + 1)
        sp = _text_widget_sprite(dict(w, text=" ".join(words[:n])), st)
        fr.paste(sp, CX - sp.width / 2, y0 + (bh - sp.height) / 2, 1.0, name=w["type"])
        return
    dx = -60 * (1 - ease_out(t / FADE_IN_S)) if fx == "slide_left" else 0
    if w["type"] == "accent" and st["accent_mode"] == "bar":
        bar = rounded((sp.width + 60, sp.height + 30), 22, _col(st, "accent"))
        fr.paste(bar, CX - bar.width / 2 + dx, y0 + dy, op, scale=sc)
        fr.paste(sp, CX - sp.width / 2 + dx, y0 + 15 + dy, op, name=w["type"], scale=sc)
        return
    fr.paste(sp, CX - sp.width / 2 + dx, y0 + dy, op, name=w["type"], scale=sc)


def _m_icon(w, st, cfg):
    return int(w.get("size", 120))


def _d_icon(fr, w, st, cfg, box, t, scene_t):
    size = int(w.get("size", 120))
    op, dy, sc = _appear(t, w.get("fx", "pop"))
    sp = icon_sprite(w.get("icon", "phone"), size, _col(st, "accent" if st["accent_mode"] == "color" else "text"))
    bob = 6 * math.sin(scene_t * 2.2)
    fr.paste(sp, CX - size / 2, box[1] + dy + bob, op, name="icon", scale=sc)


def _wordmark(st: dict[str, Any], size: int) -> Image.Image:
    return _wordmark_cached(st["text"], st["accent"], st["success"], size)


@functools.lru_cache(maxsize=32)
def _wordmark_cached(text_hex: str, accent_hex: str, tick_hex: str, size: int) -> Image.Image:
    f = _font("head", size)
    a = f.getlength("Click")
    b = f.getlength("Bid")
    asc, desc = f.getmetrics()
    img = Image.new("RGBA", (int(a + b + size * 0.9), asc + desc), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.text((0, 0), "Click", font=f, fill=_rgb(text_hex))
    d.text((a, 0), "Bid", font=f, fill=_rgb(accent_hex))
    x = a + b + size * 0.22
    cy = asc * 0.62
    s = size * 0.28
    d.polygon([(x, cy - s), (x + s * 1.1, cy), (x, cy + s)], fill=_rgb(tick_hex))
    return img


PASS_W, PASS_H = 780, 330


@functools.lru_cache(maxsize=16)
def _pass_card_base(style_key: tuple, w: int, h: int, label: str) -> Image.Image:
    st = dict(style_key)
    card = rounded((w, h), 30, _rgb(st["card"], st["card_alpha"]), _rgb(st["border"]), 2).copy()
    s = w / PASS_W
    wm = _wordmark(st, int(40 * s))
    card.alpha_composite(wm, (int(44 * s), int(40 * s)))
    tag = text_sprite("WALLET PASS", "semi", int(22 * s), _rgb(st["muted"]), tracking=0.16, max_lines=1)
    card.alpha_composite(tag, (w - tag.width - int(44 * s), int(52 * s)))
    lab = text_sprite(label, "semi", int(24 * s), _rgb(st["muted"]), tracking=0.14, max_lines=1, align="left")
    card.alpha_composite(lab, (int(44 * s), int(128 * s)))
    return card


def _style_key(st: dict[str, Any]) -> tuple:
    return tuple(sorted((k, v) for k, v in st.items() if isinstance(v, (str, int, float))))


def _balance(w: dict[str, Any], t: float) -> float:
    lo = float(w.get("from", 0.0))
    hi = float(w.get("to", lo) if w.get("to") is not None else lo)
    at = float(w.get("count_at", 0.6))
    d = float(w.get("count_dur", 1.6))
    return lo + (hi - lo) * ease_in_out((t - at) / d) if d > 0 else hi


def draw_pass(fr: Frame, st: dict[str, Any], w: dict[str, Any], x: float, y: float, t: float,
              op: float, width: int = PASS_W) -> None:
    s = width / PASS_W
    h = int(PASS_H * s)
    card = _pass_card_base(_style_key(st), width, h, str(w.get("label") or "EARNED SO FAR"))
    fr.paste(glow((width, h), 30, _rgb(st["accent"], 70), 22), x - 66, y - 66, op * 0.6)
    fr.paste(card, x, y, op, name="pass_card")
    val = _balance(w, t)
    num = text_sprite(f"${val:.2f}", "head", int(118 * s), _rgb(st["success"]), max_lines=1, align="left", max_w=width)
    fr.paste(num, x + 44 * s, y + 168 * s, op)
    if w.get("to") is not None:
        done = t - (float(w.get("count_at", 0.6)) + float(w.get("count_dur", 1.6)))
        if 0 <= done <= 0.7:
            r = (60 + 220 * ease_out(done / 0.7)) * s
            ring = Image.new("RGBA", (int(2 * r + 12), int(2 * r + 12)), (0, 0, 0, 0))
            ImageDraw.Draw(ring).ellipse((6, 6, 2 * r + 6, 2 * r + 6), outline=_rgb(st["success"]), width=8)
            fr.paste(ring, x + 44 * s + num.width / 2 - r - 6, y + 168 * s + num.height / 2 - r - 6, op * (1 - done / 0.7), cache_off=True)


def _m_pass(w, st, cfg):
    return PASS_H


def _d_pass(fr, w, st, cfg, box, t, scene_t):
    op, dy, sc = _appear(t, w.get("fx", "fade_up"))
    draw_pass(fr, st, w, CX - PASS_W / 2, box[1] + dy, t, op)


def _m_tick(w, st, cfg):
    return 64


def _d_tick(fr, w, st, cfg, box, t, scene_t):
    op, dy, sc = _appear(t, "pop")
    txt = text_sprite(str(w["text"]), "semi", int(w.get("size", 42)), _col(st, "success"), max_lines=1, max_w=COL_W - 70)
    ic = icon_sprite("tick", 40, _col(st, "success"))
    total = ic.width + 18 + txt.width
    x = CX - total / 2
    fr.paste(ic, x, box[1] + 10, op, scale=sc)
    fr.paste(txt, x + ic.width + 18, box[1] + (64 - txt.height) / 2, op, name="tick", scale=sc)


ROW_H, ROW_GAP = 116, 22


def _m_checklist(w, st, cfg):
    n = len(w.get("rows", []))
    return n * ROW_H + (n - 1) * ROW_GAP


def _badge(st: dict[str, Any], text: str, size: int = 34) -> Image.Image:
    return _badge_cached(st["accent"], st["on_accent"], text, size)


@functools.lru_cache(maxsize=32)
def _badge_cached(accent: str, on_accent: str, text: str, size: int) -> Image.Image:
    t = text_sprite(text, "head", size, _rgb(on_accent), max_lines=1)
    pill = rounded((t.width + 44, t.height + 18), (t.height + 18) // 2, _rgb(accent)).copy()
    pill.alpha_composite(t, (22, 9))
    return pill


def _d_checklist(fr, w, st, cfg, box, t, scene_t):
    rows = w.get("rows", [])
    interval = float(w.get("interval", 0.45))
    badge_at = float(w.get("badge_at", interval * len(rows) + 0.3))
    badge_gap = float(w.get("badge_gap", 0.55))
    badge = str(w.get("badge", "+pts") or "")
    checkbox = bool(w.get("checkbox", False))
    for i, row in enumerate(rows):
        row = row if isinstance(row, dict) else {"text": str(row)}
        rt = t - i * interval
        op, dy, sc = _appear(rt, w.get("fx", "slide_left"))
        if op <= 0:
            continue
        dx = -60 * (1 - ease_out(rt / FADE_IN_S))
        y = box[1] + i * (ROW_H + ROW_GAP)
        bt = t - (badge_at + i * badge_gap)
        lit = bt >= 0
        border = _col(st, "accent") if lit else _col(st, "border")
        plate = rounded((COL_W, ROW_H), 26, _col(st, "card", st["card_alpha"]), border, 3 if lit else 2)
        fr.paste(plate, CX - COL_W / 2 + dx, y, op, name="row")
        icon_name = row.get("icon", "check" if checkbox else "flag")
        if checkbox:
            icon_name = "check" if lit else "dot"
        ic = icon_sprite(icon_name, 52, _col(st, "success" if (checkbox and lit) else ("accent" if st["accent_mode"] == "color" else "text")))
        fr.paste(ic, CX - COL_W / 2 + 34 + dx, y + (ROW_H - 52) / 2, op)
        tx = text_sprite(str(row["text"]), "semi", 44, _col(st, "text"), max_w=COL_W - 300, max_lines=1, align="left", min_size=30)
        fr.paste(tx, CX - COL_W / 2 + 108 + dx, y + (ROW_H - tx.height) / 2, op)
        if badge and lit:
            b = _badge(st, str(row.get("badge", badge)))
            sc2 = 0.5 + 0.5 * ease_back(bt / 0.35)
            fr.paste(b, CX + COL_W / 2 - b.width - 28, y + (ROW_H - b.height) / 2, min(1.0, bt / 0.12) * op, scale=sc2, name="badge")


def _m_chips(w, st, cfg):
    label_h = 64 if w.get("label", "Cash out with") else 0
    if w.get("column"):
        n = len(w.get("items", []))
        return label_h + n * 128 + (n - 1) * 26
    return label_h + 96


def _chip(st: dict[str, Any], text: str, size: int = 38, height: int = 84, width: int = 0) -> Image.Image:
    return _chip_cached(st["text"], st["card"], st["border"], st["accent"], text, size, height, width)


@functools.lru_cache(maxsize=32)
def _chip_cached(text_hex, card_hex, border_hex, accent_hex, text, size=38, height=84, width=0) -> Image.Image:
    t = text_sprite(text, "semi", size, _rgb(text_hex), max_lines=1)
    pw = max(width, t.width + 64)
    pill = rounded((pw, height), height // 2, _rgb(card_hex), _rgb(accent_hex), 3).copy()
    pill.alpha_composite(t, ((pw - t.width) // 2, (height - t.height) // 2))
    return pill


def _d_chips(fr, w, st, cfg, box, t, scene_t):
    label = str(w.get("label", "Cash out with") or "")
    y = box[1]
    if label:
        op, dy, _ = _appear(t)
        lab = text_sprite(label, "semi", 40, _col(st, "text"), max_lines=1)
        fr.paste(lab, CX - lab.width / 2, y + dy, op, name="chips_label")
        y += 64
    interval = float(w.get("interval", 0.35))
    if w.get("column"):
        for i, item in enumerate(w.get("items", [])):
            c = _chip(st, str(item), 60, 128, 620)
            op, _, sc = _appear(t - 0.25 - i * interval, "pop")
            fr.paste(c, CX - c.width / 2, y + i * (128 + 26), op, scale=sc, name="chip")
        return
    chips = [_chip(st, str(c)) for c in w.get("items", [])]
    gap = 22
    total = sum(c.width for c in chips) + gap * (len(chips) - 1)
    if total > COL_W:
        raise TextOverflow(f"chips {w.get('items')} are {total}px wide, column is {COL_W}")
    x = CX - total / 2
    for i, c in enumerate(chips):
        op, _, sc = _appear(t - 0.25 - i * interval, "pop")
        fr.paste(c, x, y + 6, op, scale=sc, name="chip")
        x += c.width + gap


def _m_cta(w, st, cfg):
    return 140


def _d_cta(fr, w, st, cfg, box, t, scene_t):
    op, dy, sc = _appear(t, "pop")
    txt = text_sprite(str(w["text"]), "head", 50, _col(st, "on_accent"), max_lines=1, max_w=COL_W - 160)
    pw, ph = txt.width + 150, 116
    pulse = 1.0 + 0.025 * math.sin(max(0.0, t - 0.5) * 4.0) if t > 0.5 else 1.0
    x, y = CX - pw / 2, box[1] + 12 + dy
    fr.paste(glow((pw, ph), ph // 2, _col(st, "accent", 150), 26), x - 78, y - 78, op * 0.8, scale=sc * pulse)
    pill = rounded((pw, ph), ph // 2, _col(st, "accent"))
    fr.paste(pill, x, y, op, scale=sc * pulse, name="cta")
    fr.paste(txt, x + 50, y + (ph - txt.height) / 2, op, scale=sc * pulse)
    cx0 = x + 50 + txt.width + 34
    cy0 = y + ph / 2
    arrow = _chevron(st["on_accent"])
    fr.paste(arrow, cx0, cy0 - arrow.height / 2, op, scale=sc * pulse)


@functools.lru_cache(maxsize=8)
def _chevron(hexs: str) -> Image.Image:
    S = 4
    img = Image.new("RGBA", (28 * S, 40 * S), (0, 0, 0, 0))
    ImageDraw.Draw(img).line((4 * S, 4 * S, 22 * S, 20 * S, 4 * S, 36 * S), fill=_rgb(hexs), width=7 * S, joint="curve")
    return img.resize((28, 40), Image.LANCZOS)


def _footer_sprite(w, st, cfg) -> Image.Image:
    if w["type"] == "disclaimer":
        return text_sprite(str(cfg["disclaimer"]), "semi", int(w.get("size", 34)), _col(st, "text", 235), max_lines=3, max_w=COL_W, min_size=28)
    return text_sprite(str(cfg["fine_print"]), "body", int(w.get("size", 25)), _col(st, "muted"), max_lines=3, max_w=COL_W, min_size=22)


def _m_footer(w, st, cfg):
    return _footer_sprite(w, st, cfg).height


def _d_footer(fr, w, st, cfg, box, t, scene_t):
    # Fade only: the footer sits on the safe line, and a rise from below
    # would start under the platform UI.
    op, dy, _ = _appear(t, "none" if t >= FADE_IN_S else "fade")
    dy = 0.0
    sp = _footer_sprite(w, st, cfg)
    if w["type"] == "disclaimer":
        plate = rounded((sp.width + 48, sp.height + 28), 18, _col(st, "card", 200))
        fr.paste(plate, CX - plate.width / 2, box[1] - 14 + dy, op)
    fr.paste(sp, CX - sp.width / 2, box[1] + dy, op, name=w["type"])


def _m_logo(w, st, cfg):
    return int(int(w.get("w", 360)) * 630 / 2400)


@functools.lru_cache(maxsize=8)
def _logo(file: str, width: int) -> Image.Image:
    im = Image.open(BRAND_DIR / file).convert("RGBA")
    return im.resize((width, int(width * im.height / im.width)), Image.LANCZOS)


def _d_logo(fr, w, st, cfg, box, t, scene_t):
    op, dy, sc = _appear(t, w.get("fx", "fade_up"))
    lg = _logo(st["logo"], int(w.get("w", 360)))
    fr.paste(lg, CX - lg.width / 2, box[1] + dy, op, name="logo", scale=sc)


def _m_spacer(w, st, cfg):
    return int(w.get("h", 40))


def _d_spacer(*_a):
    return None


def _m_progress(w, st, cfg):
    return 24


def _d_progress(fr, w, st, cfg, box, t, scene_t):
    n, cur = int(w.get("steps", 3)), int(w.get("current", 1))
    op, _, _ = _appear(t)
    seg, gap = 120, 16
    total = n * seg + (n - 1) * gap
    x = CX - total / 2
    for i in range(n):
        fill = _col(st, "accent") if i + 1 <= cur else _col(st, "border")
        if i + 1 == cur:
            k = ease_out(t / 0.6)
            fr.paste(rounded((seg, 12), 6, _col(st, "border")), x, box[1] + 6, op)
            if k > 0.05:
                fr.paste(rounded((max(12, int(seg * k)), 12), 6, fill), x, box[1] + 6, op)
        else:
            fr.paste(rounded((seg, 12), 6, fill), x, box[1] + 6, op, name="progress")
        x += seg + gap


def _m_myth_fact(w, st, cfg):
    return 2 * 230 + 30


def _d_myth_fact(fr, w, st, cfg, box, t, scene_t):
    y = box[1]
    strike_at = float(w.get("strike_at", 1.0))
    fact_at = float(w.get("fact_at", 1.3))
    # MYTH card
    op, dy, _ = _appear(t)
    plate = rounded((COL_W, 230), 28, _col(st, "card", st["card_alpha"]), _col(st, "border"), 2)
    fr.paste(plate, CX - COL_W / 2, y + dy, op, name="myth")
    tag = _badge_cached(st["muted"], st["card"], "MYTH", 30)
    fr.paste(tag, CX - COL_W / 2 + 36, y + 28 + dy, op)
    # One line, so the strike-through crosses the words rather than the gap
    # between two lines.
    tx = text_sprite(str(w["myth"]), "semi", 46, _col(st, "muted"), max_w=COL_W - 80, max_lines=1, align="left", min_size=30)
    fr.paste(tx, CX - COL_W / 2 + 40, y + 92 + dy, op)
    st_t = t - strike_at
    if st_t > 0:
        k = ease_out(st_t / 0.35)
        line = Image.new("RGBA", (max(1, int((tx.width + 20) * k)), 7), _col(st, "text", 230))
        fr.paste(line, CX - COL_W / 2 + 30, y + 92 + dy + tx.height / 2 - 3, op, cache_off=True)
    # FACT card
    ft = t - fact_at
    op2, dy2, _ = _appear(ft, "slide_left")
    if op2 > 0:
        dx = -60 * (1 - ease_out(ft / FADE_IN_S))
        y2 = y + 260
        plate2 = rounded((COL_W, 230), 28, _col(st, "card", st["card_alpha"]), _col(st, "success"), 3)
        fr.paste(plate2, CX - COL_W / 2 + dx, y2, op2, name="fact")
        tag2 = _badge_cached(st["success"], "#FFFFFF" if st["accent_mode"] == "bar" else "#0B1A10", "FACT", 30)
        fr.paste(tag2, CX - COL_W / 2 + 36 + dx, y2 + 28, op2)
        tx2 = text_sprite(str(w["fact"]), "head", 50, _col(st, "text"), max_w=COL_W - 80, max_lines=2, align="left")
        fr.paste(tx2, CX - COL_W / 2 + 40 + dx, y2 + 92, op2)


def _qa_sprites(w, st):
    q = text_sprite(str(w["q"]), "head", 86, _col(st, "text"), max_w=COL_W - 40, max_lines=3)
    a = text_sprite(str(w["a"]), "semi", 52, _col(st, "on_accent"), max_w=COL_W - 100, max_lines=3)
    return q, a


def _m_qa(w, st, cfg):
    q, a = _qa_sprites(w, st)
    return 110 + q.height + 44 + a.height + 60


def _d_qa(fr, w, st, cfg, box, t, scene_t):
    q, a = _qa_sprites(w, st)
    y = box[1]
    op, dy, sc = _appear(t, "pop")
    qtag = icon_sprite("question", 90, _col(st, "accent" if st["accent_mode"] == "color" else "text"))
    fr.paste(qtag, CX - 45, y, op, scale=sc, name="qa_icon")
    fr.paste(q, CX - q.width / 2, y + 110 + dy, op, name="q")
    at = t - float(w.get("a_at", 1.0))
    op2, dy2, sc2 = _appear(at, "pop")
    if op2 > 0:
        bw, bh = a.width + 80, a.height + 60
        ya = y + 110 + q.height + 44
        bubble = rounded((bw, bh), 34, _col(st, "accent"))
        fr.paste(bubble, CX - bw / 2, ya, op2, scale=sc2, name="a")
        fr.paste(a, CX - a.width / 2, ya + 30, op2, scale=sc2)


COMPARE_COL = 404


def _m_compare(w, st, cfg):
    n = max(len(w["left"]["rows"]), len(w["right"]["rows"]))
    return 110 + n * 120 + 20


def _d_compare(fr, w, st, cfg, box, t, scene_t):
    y0 = box[1]
    for side, key in ((0, "left"), (1, "right")):
        col = w[key]
        x = CX - COL_W / 2 + side * (COMPARE_COL + 32)
        st_t = t - side * float(w.get("right_at", 1.6))
        op, dy, _ = _appear(st_t)
        if op <= 0:
            continue
        lit = side == 1
        n = max(len(w["left"]["rows"]), len(w["right"]["rows"]))
        plate = rounded((COMPARE_COL, 110 + n * 120), 28, _col(st, "card", st["card_alpha"]),
                        _col(st, "accent" if lit else "border"), 3 if lit else 2)
        fr.paste(plate, x, y0 + dy, op, name=f"compare_{key}")
        head = text_sprite(str(col["title"]), "head", 48, _col(st, "accent" if (lit and st["accent_mode"] == "color") else "text"),
                           max_w=COMPARE_COL - 40, max_lines=1)
        fr.paste(head, x + (COMPARE_COL - head.width) / 2, y0 + 30 + dy, op)
        for i, row in enumerate(col["rows"]):
            rt = st_t - 0.3 - i * float(w.get("interval", 0.35))
            rop, rdy, _ = _appear(rt)
            if rop <= 0:
                continue
            ry = y0 + 110 + i * 120
            txt = text_sprite(str(row), "semi", 42, _col(st, "text" if lit else "muted"), max_w=COMPARE_COL - 50, max_lines=2)
            fr.paste(txt, x + (COMPARE_COL - txt.width) / 2, ry + rdy + (100 - txt.height) / 2, rop)


NUM_SIZE = 300


def _m_number(w, st, cfg):
    tx = text_sprite(str(w["text"]), "head", 70, _col(st, "text"), max_lines=3)
    return int(NUM_SIZE * 1.05) + 20 + tx.height


def _d_number(fr, w, st, cfg, box, t, scene_t):
    op, dy, sc = _appear(t, "pop")
    if st["accent_mode"] == "bar":
        # Gold type on a cream ground is ~1.5:1 -- unreadable. Ink numeral on
        # a gold tile instead, the light style's highlighter rule.
        num = text_sprite(str(w["n"]), "head", int(NUM_SIZE * 0.72), _col(st, "on_accent"), max_lines=1)
        side = int(NUM_SIZE * 1.0)
        tile = rounded((side, side), 48, _col(st, "accent"))
        fr.paste(tile, CX - side / 2, box[1], op, scale=sc, name="number")
        fr.paste(num, CX - num.width / 2, box[1] + (side - num.height) / 2 + 6, op, scale=sc)
    else:
        num = text_sprite(str(w["n"]), "head", NUM_SIZE, _col(st, "accent"), max_lines=1)
        fr.paste(num, CX - num.width / 2, box[1], op, scale=sc, name="number")
    tx = text_sprite(str(w["text"]), "head", 70, _col(st, "text"), max_lines=3)
    op2, dy2, _ = _appear(t - 0.35)
    fr.paste(tx, CX - tx.width / 2, box[1] + int(NUM_SIZE * 1.05) + 20 + dy2, op2, name="number_text")


def _m_kinetic(w, st, cfg):
    return int(w.get("h", 560))


def _d_kinetic(fr, w, st, cfg, box, t, scene_t):
    """One phrase at a time, popping in, the previous one leaving upward."""
    phrases = w.get("words", [])
    interval = float(w.get("interval", 0.8))
    size = int(w.get("size", 150))
    if t < 0:
        return
    i = min(len(phrases) - 1, int(t / interval))
    lt = t - i * interval
    for j in (i - 1, i):
        if j < 0:
            continue
        p = phrases[j]
        p = p if isinstance(p, dict) else {"text": str(p)}
        color = _col(st, {"accent": "accent", "success": "success"}.get(p.get("color", "text"), "text"))
        sp = text_sprite(str(p["text"]), "head", int(p.get("size", size)), color, max_lines=3)
        cy = box[1] + box[3] / 2 - sp.height / 2
        if j == i:
            op, _, sc = _appear(lt, "pop") if j > 0 or w.get("first_pop", True) else (1.0, 0, 1.0)
            fr.paste(sp, CX - sp.width / 2, cy, op, scale=sc, name="kinetic")
        elif lt < 0.12:
            k = lt / 0.12
            fr.paste(sp, CX - sp.width / 2, cy - 160 * k, (1 - k) * 0.7)


def _m_timeline(w, st, cfg):
    n = len(w.get("rows", []))
    return n * 132 + (n - 1) * 18


def _d_timeline(fr, w, st, cfg, box, t, scene_t):
    interval = float(w.get("interval", 0.7))
    for i, row in enumerate(w.get("rows", [])):
        rt = t - i * interval
        op, dy, _ = _appear(rt, "slide_left")
        if op <= 0:
            continue
        dx = -60 * (1 - ease_out(rt / FADE_IN_S))
        y = box[1] + i * 150
        plate = rounded((COL_W, 132), 26, _col(st, "card", st["card_alpha"]), _col(st, "border"), 2)
        fr.paste(plate, CX - COL_W / 2 + dx, y, op, name="timeline_row")
        tm = text_sprite(str(row.get("time", "")), "head", 40, _col(st, "accent" if st["accent_mode"] == "color" else "text"), max_lines=1, max_w=200, align="left")
        fr.paste(tm, CX - COL_W / 2 + 34 + dx, y + (132 - tm.height) / 2, op)
        tx = text_sprite(str(row.get("text", "")), "semi", 40, _col(st, "text"), max_w=COL_W - 340, max_lines=2, align="left", min_size=28)
        fr.paste(tx, CX - COL_W / 2 + 180 + dx, y + (132 - tx.height) / 2, op)
        if row.get("badge"):
            bt = rt - 0.45
            if bt >= 0:
                b = _badge(st, str(row["badge"]))
                fr.paste(b, CX + COL_W / 2 - b.width - 26, y + (132 - b.height) / 2, min(1, bt / 0.12) * op,
                         scale=0.5 + 0.5 * ease_back(bt / 0.35), name="badge")


PHONE_W, PHONE_H = 540, 1010


def _m_phone(w, st, cfg):
    return PHONE_H + (70 if w.get("note") else 0)


@functools.lru_cache(maxsize=8)
def _phone_shell(style_key: tuple, screen: str) -> Image.Image:
    st = dict(style_key)
    shell = rounded((PHONE_W, PHONE_H), 72, _rgb("#0A0910"), _rgb("#4A4466"), 5).copy()
    inner = (PHONE_W - 36, PHONE_H - 36)
    wall = Image.new("RGBA", inner)
    top, bottom = _rgb("#2B2350"), _rgb("#0F0C1C")
    for yy in range(inner[1]):
        f = yy / inner[1]
        ImageDraw.Draw(wall).line((0, yy, inner[0], yy), fill=tuple(int(top[k] + (bottom[k] - top[k]) * f) for k in range(3)) + (255,))
    mask = _ss_rounded(inner, 56, (255, 255, 255, 255)).getchannel("A")
    shell.paste(wall, (18, 18), mask)
    d = ImageDraw.Draw(shell)
    d.rounded_rectangle((PHONE_W / 2 - 70, 34, PHONE_W / 2 + 70, 66), radius=16, fill=_rgb("#000000"))
    if screen == "lock":
        clock = text_sprite("9:41", "head", 150, _rgb("#F5F1E8", 240), max_lines=1)
        shell.alpha_composite(clock, (int((PHONE_W - clock.width) / 2), 130))
    else:  # home: a grid of plain tiles -- nobody's real apps
        tile, gap = 92, 28
        cols = 4
        x0 = int((PHONE_W - (cols * tile + (cols - 1) * gap)) / 2)
        for r in range(5):
            for c in range(cols):
                tl = _ss_rounded((tile, tile), 20, _rgb("#FFFFFF", 38))
                shell.alpha_composite(tl, (x0 + c * (tile + gap), 130 + r * (tile + gap + 20)))
    d.rounded_rectangle((PHONE_W / 2 - 80, PHONE_H - 46, PHONE_W / 2 + 80, PHONE_H - 38), radius=4, fill=_rgb("#FFFFFF", 160))
    return shell


def _d_phone(fr, w, st, cfg, box, t, scene_t):
    op, dy, _ = _appear(t)
    screen = w.get("screen", "lock")
    x, y = CX - PHONE_W / 2, box[1] + dy
    fr.paste(_phone_shell(_style_key(st), screen), x, y, op, name="phone")
    pass_at = float(w.get("pass_at", 0.6))
    pt = t - pass_at
    if screen == "lock" and pt >= 0:
        k = ease_out(pt / 0.5)
        pw = PHONE_W - 70
        draw_pass(fr, st, {**w, "count_at": float(w.get("count_at", 1.4)) - pass_at}, x + 35, y + 400 + 120 * (1 - k), pt, op * k, width=pw)
    if screen == "home" and w.get("badge_text"):
        bt = t - pass_at
        if bt >= 0:
            b = _badge(st, str(w["badge_text"]), 36)
            fr.paste(b, CX - b.width / 2, y + PHONE_H / 2 + 260, min(1, bt / 0.15) * op, scale=0.5 + 0.5 * ease_back(bt / 0.35), name="phone_badge")
    if w.get("note"):
        nt = t - float(w.get("note_at", 1.2))
        nop, ndy, _ = _appear(nt)
        sp = text_sprite(str(w["note"]), "semi", 40, _col(st, "text"), max_lines=1)
        fr.paste(sp, CX - sp.width / 2, box[1] + PHONE_H + 22 + ndy, nop, name="phone_note")


WIDGETS: dict[str, tuple[Any, Any]] = {
    "title": (_m_text, _d_text), "accent": (_m_text, _d_text), "sub": (_m_text, _d_text),
    "label": (_m_text, _d_text), "url": (_m_text, _d_text), "icon": (_m_icon, _d_icon),
    "pass_card": (_m_pass, _d_pass), "tick": (_m_tick, _d_tick), "checklist": (_m_checklist, _d_checklist),
    "chips": (_m_chips, _d_chips), "cta": (_m_cta, _d_cta), "disclaimer": (_m_footer, _d_footer),
    "fineprint": (_m_footer, _d_footer), "logo": (_m_logo, _d_logo), "spacer": (_m_spacer, _d_spacer),
    "progress": (_m_progress, _d_progress), "myth_fact": (_m_myth_fact, _d_myth_fact), "qa": (_m_qa, _d_qa),
    "compare": (_m_compare, _d_compare), "number": (_m_number, _d_number), "kinetic": (_m_kinetic, _d_kinetic),
    "timeline": (_m_timeline, _d_timeline), "phone": (_m_phone, _d_phone),
}

GAP = 34
FOOTER_GAP = 26


class LayoutError(ValueError):
    """A scene whose widgets cannot all fit inside the safe area."""


def _layout(scene: dict[str, Any], style: dict[str, Any], cfg: dict[str, Any]) -> list[tuple[dict, tuple[int, int, int, int]]]:
    """
    Static boxes for a scene's widgets, reserved from the first frame so
    nothing jumps when a later widget appears. Footer widgets stack upward from
    the bottom of the safe area; the rest are centred in what is left.
    """
    st = _palette(style, scene.get("theme", "base"))
    widgets = scene.get("widgets", []) or []
    footer = [w for w in widgets if w.get("anchor") == "footer"]
    body = [w for w in widgets if w.get("anchor") != "footer"]
    out: list[tuple[dict, tuple[int, int, int, int]]] = []
    y = SAFE_BOTTOM - 8
    for w in reversed(footer):
        h = WIDGETS[w["type"]][0](w, st, cfg)
        y -= h
        out.append((w, (SAFE_LEFT, y, COL_W, h)))
        y -= FOOTER_GAP + (14 if w["type"] == "disclaimer" else 0)
    body_bottom = y - (20 if footer else 0)
    heights = [WIDGETS[w["type"]][0](w, st, cfg) + int(w.get("pad", 0)) for w in body]
    total = sum(heights) + GAP * max(0, len(body) - 1)
    room = body_bottom - SAFE_TOP
    if total > room:
        raise LayoutError(f"scene widgets need {total}px, safe area has {room}px")
    if scene.get("valign") == "top":
        yy = SAFE_TOP + 30
    else:
        yy = SAFE_TOP + (room - total) / 2
    for w, h in zip(body, heights):
        out.append((w, (SAFE_LEFT, int(yy), COL_W, h)))
        yy += h + GAP
    return out


# ---------------------------------------------------------------------------
# Stock hook clips (licensed Mixkit footage, never the product)
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class StockClip:
    hook_id: str
    path: pathlib.Path
    trim_start: float
    license_url: str
    source_url: str


def stock_clip(cfg: dict[str, Any], hook_id: str) -> StockClip:
    import csv

    manifest = repo_data_path(cfg["hooks_manifest"])
    hooks_dir = repo_data_path(cfg["hooks_dir"])
    with manifest.open(newline="", encoding="utf-8-sig") as fh:
        for row in csv.DictReader(fh):
            if (row.get("hook_id") or "").strip() != hook_id:
                continue
            if (row.get("status") or "").strip().lower() != "ready" or not (row.get("license_url") or "").strip():
                raise MotionUnavailable(f"hook {hook_id} is not ready or has no licence on file")
            path = hooks_dir / row["filename"].strip()
            if not path.is_file():
                raise MotionUnavailable(f"hook clip {path} does not exist")
            return StockClip(hook_id, path, float(row.get("trim_start") or 0), row["license_url"].strip(),
                             (row.get("source_url") or "").strip())
    raise MotionUnavailable(f"hook {hook_id} is not in {manifest}")


def _ffmpeg_paths() -> tuple[pathlib.Path, pathlib.Path]:
    from ops.install_ffmpeg import FFMPEG, FFPROBE

    return FFMPEG, FFPROBE


class _ClipReader:
    """Decoded 1080x1920 RGB frames of a stock clip, cropped to fill, 30fps."""

    def __init__(self, clip: StockClip, dur: float) -> None:
        from ops.child_env import ffmpeg_env

        ffmpeg, _ = _ffmpeg_paths()
        self.proc = subprocess.Popen(
            [str(ffmpeg), "-v", "error", "-ss", f"{clip.trim_start:.3f}", "-t", f"{dur + 0.5:.3f}",
             "-i", str(clip.path), "-an",
             "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS}",
             "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=ffmpeg_env(),
        )
        self.last: Image.Image | None = None

    def next(self) -> Image.Image:
        raw = self.proc.stdout.read(W * H * 3) if self.proc.stdout else b""
        if len(raw) == W * H * 3:
            self.last = Image.frombytes("RGB", (W, H), raw).convert("RGBA")
        if self.last is None:
            raise MotionUnavailable("stock clip produced no frames")
        return self.last.copy()

    def close(self) -> None:
        try:
            if self.proc.stdout:
                self.proc.stdout.close()
            self.proc.kill()
            self.proc.wait(timeout=10)
        except Exception:  # noqa: BLE001
            pass


def _draw_stock_overlay(fr: Frame, scene: dict[str, Any], st: dict[str, Any], t: float) -> None:
    text = str(scene.get("text") or "")
    if not text:
        return
    sp = text_sprite(text, "head", int(scene.get("size", 76)), _rgb("#FFFFFF"), max_w=COL_W - 80, max_lines=4)
    pw, ph = sp.width + 80, sp.height + 64
    y = int(scene.get("y", 330))
    op, dy, sc = _appear(t - 0.1, "pop")
    plate = rounded((pw, ph), 30, _rgb("#0B0910", 200))
    fr.paste(plate, CX - pw / 2, y + dy, op, scale=sc)
    fr.paste(sp, CX - sp.width / 2, y + 32 + dy, op, scale=sc, name="stock_text")
    if scene.get("sub"):
        sub = text_sprite(str(scene["sub"]), "semi", 44, _rgb("#FFC53D"), max_lines=2)
        sop, sdy, _ = _appear(t - 0.6)
        fr.paste(rounded((sub.width + 50, sub.height + 30), 20, _rgb("#0B0910", 200)), CX - sub.width / 2 - 25, y + ph + 26 + sdy, sop)
        fr.paste(sub, CX - sub.width / 2, y + ph + 41 + sdy, sop, name="stock_sub")


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


class SafeZoneViolation(RuntimeError):
    """Readable content drawn under the platform UI."""


def _check_boxes(fr: Frame, t: float, problems: list[str]) -> None:
    for name, x0, y0, x1, y1 in fr.boxes:
        if x0 < SAFE_LEFT - 1 or x1 > SAFE_RIGHT + 1 or y0 < SAFE_TOP - 1 or y1 > SAFE_BOTTOM + 1:
            problems.append(f"t={t:.2f}s {name} at ({x0},{y0},{x1},{y1}) leaves the safe area")


class Renderer:
    """Frame source for one cut. `frame(i)` is a pure function of i."""

    def __init__(self, v: dict[str, Any], cfg: dict[str, Any], *, story: bool = False) -> None:
        self.v = v
        self.cfg = cfg
        self.style_name = v["style"]
        self.style = STYLES[self.style_name]
        self.slots = timeline(v, cfg, story=story)
        self.duration = sum(s.dur for s in self.slots)
        self.n_frames = int(round(self.duration * FPS))
        self.parts = particles_for(str(v["id"]))
        self.layouts = [_layout(s.scene, self.style, cfg) for s in self.slots]
        self._clips: dict[int, _ClipReader] = {}
        self.problems: list[str] = []

    def slot_at(self, t: float) -> int:
        for i, s in enumerate(self.slots):
            if t < s.start + s.dur - 1e-9:
                return i
        return len(self.slots) - 1

    def frame(self, i: int) -> Image.Image:
        t = i / FPS
        k = self.slot_at(t)
        slot = self.slots[k]
        lt = t - slot.start                     # real seconds into the slot
        et = lt / slot.scale                    # authored seconds
        authored = float(slot.scene["dur"])
        theme = slot.scene.get("theme", "base")
        st = _palette(self.style, theme)
        if slot.scene.get("type") == "stock":
            reader = self._clips.get(k)
            if reader is None:
                clip = stock_clip(self.cfg, str(slot.scene["clip"]))
                reader = self._clips[k] = _ClipReader(clip, slot.dur)
            fr = Frame(reader.next())
            _draw_stock_overlay(fr, slot.scene, st, et)
            # A hard cut out of the clip reads as a jump; dip the last 6 frames.
            rem = slot.dur - lt
            if rem < 0.2:
                veil = Image.new("RGBA", (W, H), _rgb(self.style["bg"][0], int(255 * (1 - rem / 0.2))))
                fr.im.alpha_composite(veil)
        else:
            base = background(self.style_name, theme).copy()
            prev_theme = slot.prev_theme
            if theme != prev_theme and "alt" in self.style and lt < 0.35:
                # Colour-block wipe: the new ground slides up over the old one.
                under = background(self.style_name, prev_theme).copy()
                k2 = ease_out(lt / 0.35)
                cut = int(H * (1 - k2))
                under.paste(base.crop((0, cut, W, H)), (0, cut))
                base = under
            fr = Frame(base)
            if theme == "base" or "alt" not in self.style:
                draw_particles(fr, self.style, self.parts, t)
            exit_k = 1.0
            if slot.scene.get("exit", "fade") == "fade" and k < len(self.slots) - 1:
                exit_k = max(0.0, min(1.0, (authored - et) / EXIT_S))
            sub = Frame(Image.new("RGBA", (W, H), (0, 0, 0, 0)))
            for w, box in self.layouts[k]:
                WIDGETS[w["type"]][1](sub, w, st, self.cfg, box, et - float(w.get("at", 0.0)), et)
            fr.boxes.extend(sub.boxes)
            fr.paste(sub.im, 0, 0, exit_k, cache_off=True)
        _check_boxes(fr, t, self.problems)
        return fr.im.convert("RGB")

    def close(self) -> None:
        for r in self._clips.values():
            r.close()
        self._clips.clear()


def render(
    v: dict[str, Any],
    cfg: dict[str, Any],
    out: pathlib.Path,
    *,
    story: bool = False,
    strict: bool = True,
) -> dict[str, Any]:
    """
    Render one cut to `out` (H.264 yuv420p, 30fps, 1080x1920, silent AAC
    48 kHz). Returns facts about the render. Raises `SafeZoneViolation` when
    `strict` and any readable element left the safe area.
    """
    from ops.child_env import ffmpeg_env

    ffmpeg, _ = _ffmpeg_paths()
    problems = validate_variation(v, cfg)
    if problems:
        raise MotionUnavailable("; ".join(problems))
    out = pathlib.Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    r = Renderer(v, cfg, story=story)
    started = time.monotonic()
    proc = subprocess.Popen(
        [str(ffmpeg), "-v", "error", "-y",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
         "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
         "-map", "0:v", "-map", "1:a",
         "-c:v", "libx264", "-preset", "medium", "-crf", "19", "-pix_fmt", "yuv420p",
         "-profile:v", "high", "-r", str(FPS),
         "-c:a", "aac", "-b:a", "96k", "-ar", "48000",
         "-t", f"{r.n_frames / FPS:.3f}", "-movflags", "+faststart", str(out)],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE, env=ffmpeg_env(),
    )
    try:
        assert proc.stdin is not None
        for i in range(r.n_frames):
            proc.stdin.write(r.frame(i).tobytes())
        proc.stdin.close()
        err = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
        code = proc.wait()
    finally:
        r.close()
        if proc.poll() is None:
            proc.kill()
    if code != 0:
        raise MotionUnavailable(f"ffmpeg failed ({code}): {err[-500:]}")
    if strict and r.problems:
        raise SafeZoneViolation("; ".join(r.problems[:8]))
    hook_s = r.slots[0].dur if r.slots and r.slots[0].scene.get("type") == "stock" else 0.0
    return {
        "variation": v["id"],
        "story": story,
        "seconds": r.n_frames / FPS,
        "frames": r.n_frames,
        "render_s": round(time.monotonic() - started, 2),
        "hook_s": hook_s,
        "scene_starts": [s.start for s in r.slots],
        "shows_money": shows_money([s.scene for s in r.slots], cfg),
        "stock_hooks": [
            dataclasses.asdict(stock_clip(cfg, str(s.scene["clip"])))
            for s in r.slots if s.scene.get("type") == "stock"
        ],
        "safe_zone_problems": r.problems[:20],
    }


def gate_times(v: dict[str, Any], cfg: dict[str, Any], *, story: bool = False) -> tuple[float, tuple[float, ...]]:
    """
    (still_at_s, phash strip times). The still sits a second into the SECOND
    scene -- past the hook, on the explainer itself -- and the strip samples the
    hook, the middle and the late body, because these cuts share layouts and a
    single frame would collapse them.
    """
    slots = timeline(v, cfg, story=story)
    total = sum(s.dur for s in slots)
    second = slots[1] if len(slots) > 1 else slots[0]
    still = min(second.start + min(1.4, second.dur * 0.6), total - 0.5)
    first = min(1.2, slots[0].dur * 0.7)
    return still, (first, round(total * 0.5, 2), round(total * 0.78, 2))


def describe(v: dict[str, Any], cfg: dict[str, Any], *, story: bool = False) -> str:
    """What the post shows, stated as fact, for the copywriter's brief."""
    secs = duration(v, cfg, story=story)
    kind = "Instagram/Facebook Story" if story else "vertical Reel"
    texts = on_screen_text(v, cfg, story=story)
    seen: list[str] = []
    for tx in texts:
        if tx not in seen:
            seen.append(tx)
    stock = [s for s in v["scenes"] if s.get("type") == "stock"]
    opener = (
        " It opens on a licensed stock clip (hands or an animal, nobody from "
        "ClickBid and not a user) under the on-screen line." if stock else ""
    )
    return (
        f"A {secs:.0f}-second {kind} for ClickBid: an animated motion-graphics "
        f"explainer ({v['description']}).{opener} On-screen text, in order: "
        + "; ".join(f'"{t}"' for t in seen)
        + ". The wallet pass shown is a drawn illustration, not a screenshot."
    )


# ---------------------------------------------------------------------------
# Rotation
# ---------------------------------------------------------------------------


def _history(conn: Any, asset_id: int, item_id: int, since: dt.datetime) -> list[tuple[str, dt.datetime]]:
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
    return [(vid, at) for tid, at in rows if (vid := parse_template_id(tid))]


def choose(
    conn: Any,
    *,
    asset_slug: str,
    asset_id: int,
    item_id: int,
    content_format: str | None,
    planned_for: dt.datetime | None,
) -> tuple[str, str | None]:
    """
    (variation id, repeat style or None) for this item. Deterministic in the
    DB's history.

    Never the variation used immediately before (by planned time), and
    otherwise the least-used in the window, then the longest ago, then the
    first listed -- so all fifteen are spread before any repeats. Stories may
    only take a variation with a 9-12s cut.
    """
    cfg = config(asset_slug) or {}
    pool = [v for v in (cfg.get("variations") or []) if v.get("enabled", True)]
    story = str(content_format or "").lower() in STORY_FORMATS
    if story:
        pool = [v for v in pool if is_story_capable(v)]
    if not pool:
        raise MotionUnavailable(f"no eligible motion variation for {asset_slug} ({content_format})")
    ref = planned_for or dt.datetime.now(dt.timezone.utc)
    history = _history(conn, asset_id, item_id, ref - dt.timedelta(days=HISTORY_DAYS))
    before = [h for h in history if h[1] <= ref]
    last = before[-1][0] if before else None
    eligible = [v for v in pool if v["id"] != last] or pool
    floor = dt.datetime.min.replace(tzinfo=dt.timezone.utc)
    order = {v["id"]: i for i, v in enumerate(pool)}

    def key(v: dict[str, Any]):
        uses = sum(1 for h in history if h[0] == v["id"])
        seen = [h[1] for h in before if h[0] == v["id"]]
        return (uses, seen[-1] if seen else floor, order[v["id"]])

    pick = sorted(eligible, key=key)[0]
    uses = sum(1 for h in history if h[0] == pick["id"])
    return pick["id"], repeat_style(pick, uses)


# ---------------------------------------------------------------------------
# Contact sheets and probing (render tooling)
# ---------------------------------------------------------------------------


def contact_sheet(video: pathlib.Path, out: pathlib.Path, *, every_s: float = 1.0, cols: int = 8, thumb_w: int = 216) -> pathlib.Path:
    from ops.child_env import ffmpeg_env

    ffmpeg, _ = _ffmpeg_paths()
    info = probe(video)
    secs = float(info["format"]["duration"])
    n = max(1, int(secs / every_s))
    rows = math.ceil(n / cols)
    th = int(thumb_w * H / W)
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [str(ffmpeg), "-v", "error", "-y", "-i", str(video),
         "-vf", f"fps=1/{every_s},scale={thumb_w}:{th},tile={cols}x{rows}:padding=4:color=white",
         "-frames:v", "1", str(out)],
        check=True, env=ffmpeg_env(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    return out


def probe(video: pathlib.Path) -> dict[str, Any]:
    from ops.child_env import ffmpeg_env

    _, ffprobe = _ffmpeg_paths()
    res = subprocess.run(
        [str(ffprobe), "-v", "error", "-show_format", "-show_streams", "-of", "json", str(video)],
        check=True, capture_output=True, env=ffmpeg_env(),
    )
    return json.loads(res.stdout)
