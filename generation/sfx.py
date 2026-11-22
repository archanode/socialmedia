"""
Beat sound effects on a video: hook, transitions, payoff, CTA.

Every video lane since 2026-10-28 (`families: ["*"]` in the manifest); UGC
only before that.

OPERATOR, 2026-10-26: "you can use specific samples for different elements in
the clips (like when the CTA shows, the hook, transitions), those samples are
royalty free so they can be used".

The library, its licences and every timing and gain are `config/assets/
sfx.yaml`; read its header for which sounds were left out and why. This module
does three things, and the first two are pure so they are testable without
ffmpeg:

  `cues()`   WHEN each effect fires, from the cut's own shot durations.
  `plan()`   WHICH file plays at each cue, seeded so a rebuild is identical.
  `add()`    the ffmpeg mix, on top of whatever audio the video already has.

MIXED AFTER THE SOUNDTRACK, never before. `soundtrack.add` drops a video's own
audio for every `music_only` brand, so effects mixed first would be thrown
away; mixed after, they ride on the music. Both run before the QA gates and
C2PA, so the gates judge, and the signature covers, the file that ships.

NEVER RAISES. Like the soundtrack, an effect is never worth a lost post: a
missing library, an unlisted brand or a failed mix returns None and the video
ships with the audio it already had.
"""

from __future__ import annotations

import dataclasses
import hashlib
import logging
import pathlib
import subprocess
from typing import Any, Sequence

import yaml

from ops.child_env import ffmpeg_env

log = logging.getLogger(__name__)

REPO = pathlib.Path(__file__).resolve().parent.parent
CONFIG = REPO / "config" / "assets" / "sfx.yaml"

CUES = ("hook", "transition", "payoff", "cta")

#: Defaults when the manifest omits a value; the manifest is the authority.
_DEFAULT_GAIN_DB = {"hook": -4.0, "transition": -11.0, "payoff": -5.0, "cta": -6.0}


@dataclasses.dataclass(frozen=True)
class Sound:
    cue: str
    id: str
    path: pathlib.Path
    seconds: float


@dataclasses.dataclass(frozen=True)
class Cue:
    """One effect at one moment: which cue, when (s), which file, how loud."""

    cue: str
    at_s: float
    sound: Sound
    gain_db: float


def _config() -> dict[str, Any]:
    try:
        cfg = yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    cfg["_sourced"] = _overlay()
    return cfg


#: Machine-written by `ops/audio_library.py` (Soundza / Openverse, 2026-11-21).
OVERLAY = REPO / "config" / "assets" / "sfx_sourced.yaml"


def _overlay() -> dict[str, Any]:
    try:
        return yaml.safe_load(OVERLAY.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}


def applies_to(template_family: str | None, cfg: dict[str, Any] | None = None) -> bool:
    """
    Does this template family get effects? The ones the manifest lists, or
    every video when it lists `"*"`. Only video lanes call this, so the
    wildcard cannot reach a still.
    """
    cfg = _config() if cfg is None else cfg
    families = {str(f).strip().lower() for f in (cfg.get("families") or ())}
    return "*" in families or str(template_family or "").strip().lower() in families


def palette(asset_slug: str, cfg: dict[str, Any] | None = None) -> dict[str, list[Sound]]:
    """
    This brand's sounds per cue, present on disk and licensed, manifest order.

    A sound with no `license_url` is not a sound: it is never played, whatever
    a brand list says -- the same rule `soundtrack.tracks_for` applies.
    """
    cfg = _config() if cfg is None else cfg
    # The Soundza / Openverse overlay (2026-11-21, `ops/audio_library.py`),
    # attached by `_config()` under `_sourced`. A hand-built cfg (the tests)
    # carries none and gets exactly the manifest it passed.
    overlay = cfg.get("_sourced") or {}
    wanted = (cfg.get("brands") or {}).get(asset_slug) or {}
    sourced = (overlay.get("brands") or {}).get(asset_slug) or {}
    root = REPO / str(cfg.get("sfx_dir") or "creatives/sfx")
    by_key: dict[tuple[str, str], Sound] = {}
    for s in [*(cfg.get("sounds") or ()), *(overlay.get("sounds") or ())]:
        if not s.get("license_url") or s.get("cue") not in CUES:
            continue
        path = root / str(s.get("file") or "")
        if path.is_file():
            key = (str(s["cue"]), str(s["id"]))
            by_key[key] = Sound(key[0], key[1], path, float(s.get("seconds") or 0))
    out: dict[str, list[Sound]] = {}
    for cue in CUES:
        # Per cue: the overlay's sounds when any are on disk, else the curated
        # ones -- a half-filled overlay never silences a cue the brand had.
        mine = [by_key[(cue, str(i))] for i in (sourced.get(cue) or ()) if (cue, str(i)) in by_key]
        out[cue] = mine or [
            by_key[(cue, str(i))] for i in (wanted.get(cue) or ()) if (cue, str(i)) in by_key
        ]
    return out


def cues(
    shot_durations: Sequence[float],
    total_s: float | None = None,
    cfg: dict[str, Any] | None = None,
) -> list[tuple[str, float]]:
    """
    (cue, seconds) for a cut made of these shots, in time order. Pure.

    hook at 0; a transition at every cut BEFORE the payoff shot, led in so the
    swoosh arrives with the cut rather than after it; payoff at the start of
    the second-to-last shot; CTA at the start of the last. With fewer than
    three shots there is no middle: hook and CTA only. Every time is clamped
    inside the cut.
    """
    cfg = _config() if cfg is None else cfg
    durs = [max(0.0, float(d)) for d in shot_durations if d is not None]
    if not durs:
        return []
    total = float(total_s) if total_s else sum(durs)
    starts = []
    acc = 0.0
    for d in durs:
        starts.append(acc)
        acc += d
    n = len(durs)
    lead = float(cfg.get("transition_lead_s", 0.15))
    pay_off = float(cfg.get("payoff_offset_s", 0.25))
    cta_off = float(cfg.get("cta_offset_s", 0.10))
    out: list[tuple[str, float]] = [("hook", 0.0)]
    if n >= 3:
        payoff_shot = n - 2
        for i in range(1, payoff_shot):
            out.append(("transition", max(0.0, starts[i] - lead)))
        out.append(("payoff", starts[payoff_shot] + pay_off))
    if n >= 2:
        out.append(("cta", starts[n - 1] + cta_off))
    limit = max(0.0, total - 0.05)
    return [(c, round(min(t, limit), 3)) for c, t in out]


def plan(
    asset_slug: str,
    seed: str,
    shot_durations: Sequence[float],
    total_s: float | None = None,
    cfg: dict[str, Any] | None = None,
) -> list[Cue]:
    """The effects for this video: a file per cue, chosen by `seed`. Pure."""
    cfg = _config() if cfg is None else cfg
    sounds = palette(asset_slug, cfg)
    gains = {**_DEFAULT_GAIN_DB, **{k: float(v) for k, v in (cfg.get("gain_db") or {}).items()}}
    out: list[Cue] = []
    for index, (cue, at) in enumerate(cues(shot_durations, total_s, cfg)):
        options = sounds.get(cue) or []
        if not options:
            continue
        h = int(hashlib.sha256(f"sfx:{asset_slug}:{seed}:{cue}:{index}".encode()).hexdigest(), 16)
        out.append(Cue(cue, at, options[h % len(options)], gains.get(cue, -8.0)))
    return out


def filter_graph(
    planned: Sequence[Cue],
    *,
    has_audio: bool,
    duration_s: float,
    limiter: float = 0.95,
    base_gain_db: float = 0.0,
) -> str:
    """
    The `-filter_complex` for the mix. Pure. Input 0 is the video; input i+1 is
    `planned[i]`'s file. A video with no audio stream gets a silent bed of its
    own length, so the effects always have something to sit on.

    `base_gain_db` lowers the existing audio (the soundtrack) under the
    effects. The Mixkit beds are mastered hot -- measured 2026-10-26 at -0.4 dB
    peak on a solo bed -- and an effect a few dB under a full-level bed is felt
    more than heard.
    """
    fmt = "aformat=sample_rates=48000:channel_layouts=stereo"
    parts = [
        f"[0:a]{fmt},volume={base_gain_db:.1f}dB[base]"
        if has_audio
        else f"anullsrc=r=48000:cl=stereo,atrim=0:{duration_s:.3f},{fmt}[base]"
    ]
    labels = []
    for i, cue in enumerate(planned, start=1):
        ms = int(round(cue.at_s * 1000))
        parts.append(f"[{i}:a]{fmt},volume={cue.gain_db:.1f}dB,adelay={ms}|{ms}[s{i}]")
        labels.append(f"[s{i}]")
    parts.append(
        f"[base]{''.join(labels)}amix=inputs={len(planned) + 1}:duration=first:"
        f"dropout_transition=0:normalize=0,alimiter=limit={limiter:.2f}[a]"
    )
    return ";".join(parts)


def add(
    video: pathlib.Path,
    out: pathlib.Path,
    *,
    asset_slug: str,
    seed: str,
    shot_durations: Sequence[float],
) -> dict[str, Any] | None:
    """
    Write `video` with its beat effects to `out`. Returns what was used, or
    None (nothing planned for this brand, or the mix failed -- logged, never
    raised).
    """
    try:
        from generation import soundtrack

        duration, has_audio, _mean = soundtrack._probe(video)
        if duration <= 0:
            return None
        cfg = _config()
        planned = plan(asset_slug, seed, shot_durations, duration, cfg)
        if not planned:
            return None
        graph = filter_graph(
            planned,
            has_audio=has_audio,
            duration_s=duration,
            limiter=float(cfg.get("limiter", 0.95)),
            base_gain_db=float(cfg.get("base_gain_db", 0.0)),
        )
        ffmpeg, _ = soundtrack._ffmpeg()
        cmd = [ffmpeg, "-v", "error", "-y", "-i", str(video)]
        for cue in planned:
            cmd += ["-i", str(cue.sound.path)]
        cmd += [
            "-filter_complex", graph, "-map", "0:v", "-map", "[a]", "-c:v", "copy",
            "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-t", f"{duration:.3f}",
            "-movflags", "+faststart", str(out),
        ]
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(cmd, check=True, capture_output=True, timeout=300, env=ffmpeg_env())
        return {
            "cues": [{"cue": c.cue, "at_s": c.at_s, "sound": c.sound.id, "gain_db": c.gain_db} for c in planned],
            "base_audio": "kept" if has_audio else "silent_bed",
        }
    except Exception as exc:  # noqa: BLE001 -- an effect is never worth a lost post
        log.warning("sfx: none added to %s (%s: %s)", video.name, type(exc).__name__, exc)
        return None
