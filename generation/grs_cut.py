"""
The cut lane: hook clip -> real gameplay made vertical -> QR end card.

ANY ASSET WHOSE RECORD HAS A `video_cut` BLOCK is built here (the stage asks
`cuts(slug, "video")`). It began as Gin Rummy Super's standing video strategy
and kept the module name; Word Match joined it on 2026-10-06 (operator: "copy
the same concept we made for gin rummy super videos ... for word match ... from
now on"). Everything asset-specific -- the renderer's brand preset, the game's
name, the end-card title, the band zoom, the hooks and the bodies -- is read
from that block, and a block that omits a key gets Gin Rummy Super's behaviour
exactly as it was, so its renders are byte-for-byte unchanged.

OPERATOR, 2026-10-04: "these instructions will become the basic strategy default
for video posts for the gin rummy super". The instructions are
`GRS_VIDEO_SYSTEM_PROMPT.md` at the repo root, and the renderer they specify is
the operator's own `grs_video_builder.py`, also at the root. This module is the
seam between that renderer and the pipeline: it decides WHAT one post is built
from (a `CutPlan`), hands the renderer absolute paths and this system's ffmpeg,
and then proves the QR in the result scans to the post's own link.

WHY THE OPERATOR'S RENDERER AND NOT `ops.hook_stitch`. The guide fixes the look
-- a sharp gameplay band over a blurred, colour-lifted copy of the same footage
(no black bars), gold beat captions, a QR badge in the last part of the body and
a branded end card -- and ships a reference render of it. Re-implementing that
here would be a second renderer whose output nobody approved. Calling the file
the operator edits means a change to the look is a change to one file.

WHAT IS DECIDED HERE, AND WHERE IT IS RECORDED:

  * The BODY is a window of one of the operator's recordings, declared under
    `video_cut.bodies` in the asset record, and it must sit inside a REVIEWED
    `gameplay.video` segment of the same file (`_require_reviewed`). The review
    is what keeps the video-poker recording out; a body cannot route around it.
  * The HOOK is a row of the hook manifest with `status: ready`, a file on disk
    and a licence recorded. A row without a licence URL is not a hook.
  * The PLAN for a scheduled post is written into `content_attributes.
    template_id` as `B1:H05` or `B1:H05:2` (body, hook, headline index), so the
    post that renders is the post that was scheduled, and the same item always
    rebuilds identically. An item without one (a calendar item) draws from its
    id, the treated lane's argument for determinism.

NO MODEL, NO CREDITS. Every pixel is a licensed stock clip, the operator's own
screen recording, or text the asset record wrote. The QR is checked by DECODING
it from rendered frames (zxing-cpp) -- the guide's "scan-test every video" --
because a QR that draws but does not scan is invisible to every other gate.
"""

from __future__ import annotations

import argparse
import csv
import dataclasses
import importlib.util
import pathlib
import re
import subprocess
from typing import Any, Iterable, Sequence

from generation import compliance
from ops.child_env import ffmpeg_env

__all__ = [
    "CUT_JOB_TYPE",
    "CutPlan",
    "CutUnavailable",
    "Hook",
    "QrMismatch",
    "STORY_FORMATS",
    "cuts",
    "parse_template",
    "plan_for",
    "ready_hooks",
    "render",
    "verify_qr",
]

REPO = pathlib.Path(__file__).resolve().parent.parent

#: The `generation_jobs.model` / C2PA model name of a cut.
CUT_JOB_TYPE = "grs_video_builder"

#: Formats that get the short Stories cut (guide section 6: 9-12 seconds).
STORY_FORMATS = frozenset({"story_video"})

#: The hook's on-screen text is capped by the guide at 12 words.
HOOK_TEXT_MAX_WORDS = 12

#: Stories run 9-12s, so the hook gets at most this much of them.
STORY_HOOK_MAX_S = 2.0


class CutUnavailable(RuntimeError):
    """The asset record or the hook library cannot produce this plan."""


class QrMismatch(RuntimeError):
    """The rendered QR does not decode to this post's link."""


@dataclasses.dataclass(frozen=True)
class Hook:
    hook_id: str
    archetype: str
    path: pathlib.Path
    trim_start: float
    trim_dur: float
    text: str
    people: str


@dataclasses.dataclass(frozen=True)
class CutPlan:
    key: str
    body_id: str
    story: bool
    recording: pathlib.Path
    body_start: float
    body_dur: float
    beats: tuple[dict[str, Any], ...]
    headline: str
    hook: Hook
    hook_dur: float
    shows: str
    angle: str
    # Read from the asset record; the defaults are Gin Rummy Super's so a plan
    # built without them (a test, an older caller) describes what it always did.
    game: str = "Gin Rummy Super"
    end_title: str = "Gin Rummy Super - Play Now!"
    # A portrait capture's (y, h) source rows and its own zoom, from the body or
    # the block. None renders the landscape band exactly as before.
    crop: tuple[int, int] | None = None
    zoom: float | None = None

    def describe(self) -> str:
        """What the post shows, stated as fact, for the copywriter's brief."""
        kind = "Instagram Story (9-12 seconds)" if self.story else "vertical Reel"
        beats = ", ".join(f'"{b["text"]}"' for b in self.beats)
        return (
            f"A {kind} for {self.game}. It opens on a {self.hook_dur:.1f}-"
            f"second licensed stock clip ({self.hook.archetype.replace('_', ' ')}) "
            f'with the on-screen text "{self.hook.text}". It then cuts to real '
            f"gameplay: {self.shows}. Headline on screen: \"{self.headline}\"; "
            f"big captions during play: {beats}. It ends on a card reading "
            f'"{self.end_title}" and "Game link in Bio" with a QR code. '
            f"The person or animal in the opening clip is stock footage, not a "
            f"player: never describe them as one or quote them."
        )


def _config(asset_slug: str) -> dict[str, Any] | None:
    block = compliance.load_asset_record(asset_slug).get("video_cut")
    return block if isinstance(block, dict) else None


def _game_and_title(asset_slug: str, cfg: dict[str, Any]) -> tuple[str, str]:
    """
    The game's name for the brief and the end card's title line.

    `video_cut.game_name` wins, else the record's `name`; `video_cut.end_title`
    wins, else "<game> - Play Now!". Gin Rummy Super sets neither, and its
    record's name gives exactly the strings this module used to hard-code.
    """
    game = str(cfg.get("game_name") or "").strip()
    if not game:
        game = str(compliance.load_asset_record(asset_slug).get("name") or asset_slug)
    title = str(cfg.get("end_title") or "").strip() or f"{game} - Play Now!"
    return game, title


def cuts(asset_slug: str, kind: str) -> bool:
    """True when this asset's `kind` items are built by the cut lane."""
    if kind != "video":
        return False
    try:
        return _config(asset_slug) is not None
    except Exception:  # noqa: BLE001 -- no record means no lane, not a crash
        return False


def _path(value: str) -> pathlib.Path:
    path = pathlib.Path(value)
    return path if path.is_absolute() else REPO / path


def _float(value: Any, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def ready_hooks(asset_slug: str) -> list[Hook]:
    """
    Every hook the manifest marks `ready` whose clip exists and whose licence is
    recorded. A row missing either is skipped, never guessed at: a hook without
    a licence on file is exactly the clip the guide's rule 1 forbids.
    """
    cfg = _config(asset_slug)
    if cfg is None:
        raise CutUnavailable(f"{asset_slug} has no video_cut block")
    hooks_dir = _path(cfg["hooks_dir"])
    manifest = _path(cfg["hooks_manifest"])
    if not manifest.is_file():
        raise CutUnavailable(f"hook manifest {manifest} does not exist")
    hooks: list[Hook] = []
    with manifest.open(newline="", encoding="utf-8-sig") as handle:
        for row in csv.DictReader(handle):
            if (row.get("status") or "").strip().lower() != "ready":
                continue
            name = (row.get("filename") or "").strip()
            if not name or not (row.get("license_url") or "").strip():
                continue
            path = hooks_dir / name
            text = (row.get("overlay_text_1") or "").strip()
            if not path.is_file() or not text:
                continue
            if len(text.split()) > HOOK_TEXT_MAX_WORDS:
                continue
            hooks.append(
                Hook(
                    hook_id=(row.get("hook_id") or "").strip(),
                    archetype=(row.get("archetype") or "").strip(),
                    path=path,
                    trim_start=_float(row.get("trim_start"), 0.0),
                    trim_dur=min(3.0, max(1.5, _float(row.get("trim_dur"), 2.8))),
                    text=text,
                    people=(row.get("people_on_camera") or "").strip(),
                )
            )
    return sorted(hooks, key=lambda h: h.hook_id)


def parse_template(template_id: str | None) -> tuple[str, str, int] | None:
    """`B1:H05` or `B1:H05:2` -> (body, hook, headline index); else None."""
    if not template_id:
        return None
    parts = str(template_id).strip().split(":")
    if len(parts) not in (2, 3) or not all(parts[:2]):
        return None
    index = int(parts[2]) if len(parts) == 3 and parts[2].isdigit() else 0
    return parts[0], parts[1], index


def _require_reviewed(asset_slug: str, file: str, start: float, end: float) -> None:
    """The body's window must sit inside a reviewed segment of the same file."""
    from generation.gameplay import gameplay_config

    config = gameplay_config(asset_slug)
    if config is None:
        raise CutUnavailable(f"{asset_slug} has no gameplay review")
    for segment in config.video_segments:
        if segment.file == file and segment.start <= start and end <= segment.end + 1e-6:
            return
    raise CutUnavailable(
        f"{file} [{start}, {end}] is not inside any reviewed gameplay.video "
        f"segment. Review the window first; a body cannot route around the review."
    )


def _require_clean_on_screen(asset_slug: str, texts: Sequence[str]) -> None:
    """
    Every word burned into the picture must clear the asset's term lists.

    WHY, 2026-10-06. Caption compliance never sees the video: the hook text,
    headline and beat captions are pixels. Hook H08 shipped into the manifest
    reading "just ONE more hand" -- a gambling-harm phrase the asset record
    blocks by name -- and only the copywriter's brief gate noticed, by refusing
    every tick. The on-screen words are content; they get the caption's lists.
    """
    rules = compliance.load_compliance_rules(asset_slug)
    for text in texts:
        for term in (*rules.deny_terms, *rules.review_terms):
            match = compliance.term_pattern(term).search(text or "")
            if match:
                raise CutUnavailable(
                    f"on-screen text {text!r} names the blocked term {term!r} "
                    f"(matched {match.group(0)!r}). Rewrite it in the hook "
                    f"manifest or the video_cut block."
                )


def plan_for(
    item_id: int,
    asset_slug: str,
    content_format: str | None,
    template_id: str | None = None,
) -> CutPlan:
    """The cut for one item. Deterministic: same inputs, same post."""
    cfg = _config(asset_slug)
    if cfg is None:
        raise CutUnavailable(f"{asset_slug} has no video_cut block")
    bodies: dict[str, Any] = cfg.get("bodies") or {}
    hooks = ready_hooks(asset_slug)
    if not hooks:
        raise CutUnavailable(
            "no hook in the manifest is ready (status=ready, file present, "
            "licence recorded)"
        )
    story = str(content_format or "").strip().lower() in STORY_FORMATS

    parsed = parse_template(template_id)
    if parsed is not None:
        body_id, hook_id, headline_index = parsed
        by_id = {h.hook_id: h for h in hooks}
        if hook_id not in by_id:
            raise CutUnavailable(
                f"planned hook {hook_id} is not ready in the manifest"
            )
        hook = by_id[hook_id]
    else:
        defaults = cfg.get("default_bodies") or sorted(bodies)
        body_id = str(defaults[item_id % len(defaults)])
        # A stride coprime with any small library spreads neighbouring items
        # across hooks rather than walking them in order.
        hook = hooks[(item_id * 7) % len(hooks)]
        headline_index = item_id
    if body_id not in bodies:
        raise CutUnavailable(f"unknown body {body_id}")
    body = bodies[body_id]

    window = body.get("story") if story else body
    if story and not window:
        raise CutUnavailable(f"body {body_id} declares no story cut")
    start = float(window["start"])
    dur = float(window["dur"])
    _require_reviewed(asset_slug, str(body["file"]), start, start + dur)

    recording = _path(cfg["recordings_dir"]) / str(body["file"])
    if not recording.is_file():
        raise CutUnavailable(f"recording {recording} does not exist")

    headlines = list(body.get("headlines") or [""])
    headline = str(headlines[headline_index % len(headlines)])
    beats = tuple(dict(b) for b in window.get("beats") or ())
    _require_clean_on_screen(
        asset_slug, [hook.text, headline, *(str(b.get("text", "")) for b in beats)]
    )
    hook_dur = min(hook.trim_dur, STORY_HOOK_MAX_S) if story else hook.trim_dur
    game, end_title = _game_and_title(asset_slug, cfg)
    _require_clean_on_screen(asset_slug, [end_title, str(cfg.get("end_bio") or "")])
    key = f"{body_id}{'s' if story else ''}:{hook.hook_id}:{headline_index % len(headlines)}"
    crop = body.get("crop") or cfg.get("crop")
    zoom = body.get("zoom", cfg.get("zoom"))
    return CutPlan(
        key=key,
        body_id=body_id,
        story=story,
        recording=recording,
        body_start=start,
        body_dur=dur,
        beats=beats,
        headline=headline,
        hook=hook,
        hook_dur=hook_dur,
        shows=str(body.get("shows") or ""),
        angle=str(body.get("angle") or ""),
        game=game,
        end_title=end_title,
        crop=(int(crop[0]), int(crop[1])) if crop else None,
        zoom=float(zoom) if zoom is not None else None,
    )


def _builder(asset_slug: str) -> Any:
    """Import the operator's renderer by path, pointed at this system's ffmpeg."""
    from ops.install_ffmpeg import FFMPEG, FFPROBE

    cfg = _config(asset_slug) or {}
    source = _path(str(cfg.get("renderer") or "grs_video_builder.py"))
    if not source.is_file():
        raise CutUnavailable(f"renderer {source} does not exist")
    spec = importlib.util.spec_from_file_location("grs_video_builder", source)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    module.FFMPEG_BIN = str(FFMPEG)
    module.FFPROBE_BIN = str(FFPROBE)
    # It runs in THIS process, so its ffmpeg children would otherwise inherit
    # the orchestrator's environment (WR-06). The tripwire scans packages and
    # cannot see a root-level file, so `tests/test_grs_cut.py` pins this.
    module.CHILD_ENV = ffmpeg_env()
    return module


def render(
    plan: CutPlan,
    *,
    asset_slug: str,
    link: str,
    out: pathlib.Path,
) -> dict[str, Any]:
    """Render one cut to `out` and prove its QR scans to `link`."""
    if not link:
        raise CutUnavailable("a cut needs the post's link for its QR code")
    cfg = _config(asset_slug) or {}
    builder = _builder(asset_slug)
    out = pathlib.Path(out).resolve()
    out.parent.mkdir(parents=True, exist_ok=True)
    logo = _path(str(cfg.get("logo") or ""))
    job = {
        # ABSOLUTE PATHS ONLY: the renderer runs ffmpeg with its temp folder as
        # the working directory, where a relative path resolves to nothing.
        "hook": str(plan.hook.path.resolve()),
        "hook_start": plan.hook.trim_start,
        "hook_dur": plan.hook_dur,
        "hook_text": plan.hook.text,
        "gameplay": str(plan.recording.resolve()),
        "body_start": plan.body_start,
        "body_dur": plan.body_dur,
        "headline": plan.headline,
        "beats": list(plan.beats),
        "link": link,
        "out": str(out),
        "logo": str(logo) if logo.is_file() else None,
        "transition": str(cfg.get("transition") or "fadewhite"),
        # The renderer's colour/title preset (grs_video_builder.BRANDS).
        "brand": str(cfg.get("brand") or "grs"),
    }
    # Set only when the record asks, so an asset that omits them renders with
    # the renderer's own defaults exactly as before (zoom 1.2, the preset's
    # title). Word Match's 848x384 captures need zoom <= 1.1 to stay sharp.
    zoom = plan.zoom if plan.zoom is not None else cfg.get("zoom")
    if zoom is not None:
        job["zoom"] = float(zoom)
    if plan.crop is not None:
        job["crop"] = list(plan.crop)
    if cfg.get("end_title"):
        job["end_title"] = plan.end_title
    if cfg.get("end_bio"):
        job["end_bio"] = str(cfg["end_bio"])
    result = builder.build(job, argparse.Namespace(keep_temp=False))
    hook_s = float(result.get("hook_s") or plan.hook_dur)
    body_s = float(result.get("body_s") or plan.body_dur)
    seconds = float(result["seconds"])
    # The end card's middle, and late in the body where the QR badge shows.
    verify_qr(out, link, at_s=(seconds - 1.2, hook_s + body_s * 0.85))
    return result


def verify_qr(video: pathlib.Path, link: str, *, at_s: Sequence[float]) -> None:
    """Decode the QR at each time; every one must be exactly `link`."""
    import tempfile

    import zxingcpp
    from PIL import Image

    from ops.install_ffmpeg import FFMPEG

    with tempfile.TemporaryDirectory(prefix="grs-qr-") as tmp:
        for i, t in enumerate(at_s):
            frame = pathlib.Path(tmp) / f"qr-{i}.png"
            subprocess.run(
                [str(FFMPEG), "-v", "error", "-y", "-ss", f"{max(0.0, t):.2f}",
                 "-i", str(video), "-frames:v", "1", str(frame)],
                check=True, capture_output=True, timeout=120,
                env=ffmpeg_env(),
            )
            found = [r.text for r in zxingcpp.read_barcodes(Image.open(frame))]
            if link not in found:
                raise QrMismatch(
                    f"QR at {t:.1f}s decodes to {found or 'nothing'}, not {link}"
                )


def _cut_key_parts(key: str) -> tuple[str, str, str] | None:
    parts = str(key).split(":")
    if len(parts) < 2 or not re.match(r"^B[0-9]+s?$", parts[0]):
        return None
    return parts[0], parts[1], parts[2] if len(parts) > 2 else "0"


def fresh_template(asset_slug: str, item_id: int, content_format: str | None,
                   used: Iterable[str]) -> str | None:
    """
    A cut for an item the calendar left unplanned.

    `used` is the asset's cut history: plan keys like `B1:H05:2`, with Stories
    keyed `B1s:...` (a Story cuts a different window, so it is its own pair
    space). Pass it MOST RECENT FIRST (a list) to get recency rules; a set is
    accepted and simply has no order.

    Hooks rotate round-robin (the one shown longest ago wins, across Reels and
    Stories), then a pair this format never used, then the stalest pair; the
    headline is one that pair has not carried yet where one is left. Same item
    and history, same cut. Never a headline-only repeat of a recent cut: measured 2026-11-22, Blitzmate
    ran out of its 14 pairs and got `B1:B12:1` after `B1:B12:0`; the headline is
    hidden under the beat captions, so the pHash gate saw the same picture and
    refused it (rightly -- it was the same post).

    History, 2026-10-08: item-id arithmetic repeated every 18 items on Word
    Match (item 372 was item 354's cut). Returns None when nothing is left.
    """
    import hashlib

    cfg = _config(asset_slug)
    if cfg is None:
        return None
    bodies: dict[str, Any] = cfg.get("bodies") or {}
    story = str(content_format or "").strip().lower() in STORY_FORMATS
    names = [b for b in dict.fromkeys(cfg.get("default_bodies") or sorted(bodies))
             if b in bodies and (not story or bodies[b].get("story"))]
    hooks = [h.hook_id for h in ready_hooks(asset_slug)]
    if not names or not hooks:
        return None

    def rank(*parts: Any) -> str:
        return hashlib.sha256(":".join(str(p) for p in (asset_slug, item_id, *parts)).encode()).hexdigest()

    history = [k for k in (_cut_key_parts(u) for u in used) if k is not None]
    mark = "s" if story else ""
    ordered = isinstance(used, (list, tuple))
    last_seen: dict[tuple[str, str], int] = {}
    headlines_used: dict[tuple[str, str], set[str]] = {}
    for age, (body, hook, idx) in enumerate(history):
        if body != body.rstrip("s") + mark:
            continue                       # the other format's pair space
        pair = (body.rstrip("s"), hook)
        last_seen.setdefault(pair, age)
        headlines_used.setdefault(pair, set()).add(idx)

    pairs = sorted(((b, h) for b in names for h in hooks), key=lambda p: rank(*p))

    def headline_for(pair: tuple[str, str]) -> int:
        n = len(bodies[pair[0]].get("headlines") or [""])
        taken = headlines_used.get(pair, set())
        for k in range(n):
            i = (item_id + k) % n
            if str(i) not in taken:
                return i
        return item_id % n

    # HOOK FIRST. Measured on real renders 2026-11-22 (Blitzmate): a headline-
    # only change reads pHash distance 0, the same hook over the other body 4
    # (the gate refuses <= 5), a different hook 18-30. The hook is what makes a
    # cut a different post, so hooks go round-robin -- always the one shown
    # longest ago (never-shown first) -- and pair novelty only breaks ties.
    hook_age: dict[str, int] = {}
    if ordered:
        for age, (_, hook, _) in enumerate(history):
            hook_age.setdefault(hook, age)
    never = len(history) + 1

    def preference(p: tuple[str, str]) -> tuple[int, int, int, str]:
        return (
            -hook_age.get(p[1], never),      # stalest hook first
            0 if p not in last_seen else 1,  # then a pair this format never used
            -last_seen.get(p, never),        # then the stalest pair
            rank(*p),
        )

    if not pairs:
        return None
    p = min(pairs, key=preference)
    return f"{p[0]}:{p[1]}:{headline_for(p)}"
