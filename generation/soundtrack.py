"""
A soundtrack under every video post. Operator, 2026-10-08: "add soundtrack to
all the video posts/stories/reels ... do this to all projects in all channels".

The library and its licences are `config/assets/music.yaml`; read its header
for why the music is mixed INTO the file rather than attached on the platform
(Instagram's catalogue reaches only Reels, Facebook's API has no music at all).

Two modes, decided by measuring the video's own audio:

  bed   the video already has sound (a stock hook, game audio): the music goes
        UNDER it at `bed_gain_db`, so a voice or a sound effect still lands.
  solo  the video is silent (the motion lane, generated clips): the music is
        the audio, at `solo_gain_db`.

A brand listed under `music_only` always gets `solo`: its video's own audio is
DROPPED and the music is the only sound. Operator, 2026-10-23, on Gin Rummy
Super: the screen recordings carry the game's own music, and under `bed` it
took over from ours a few seconds in.

Deterministic: the track and its start point are seeded by `seed` (the
variant), so a rebuilt post carries the same music. Never raises for a
missing library or an unlisted brand -- it returns None and the post ships
with the sound it already had; a soundtrack is never worth a lost post.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
import pathlib
import subprocess
from typing import Any

import yaml

from ops.child_env import ffmpeg_env

log = logging.getLogger(__name__)

REPO = pathlib.Path(__file__).resolve().parent.parent
CONFIG = REPO / "config" / "assets" / "music.yaml"
#: Below this mean volume a track counts as silent (ffmpeg writes -91 dB for
#: the motion lane's empty audio stream).
SILENT_DB = -60.0


@dataclasses.dataclass(frozen=True)
class Track:
    id: str
    path: pathlib.Path
    mood: str
    seconds: float


def _config() -> dict[str, Any]:
    try:
        return yaml.safe_load(CONFIG.read_text(encoding="utf-8")) or {}
    except OSError:
        return {}


def _asset_platforms(asset_slug: str) -> frozenset[str] | None:
    """Every platform this brand has a channel on, or None when unreadable."""
    try:
        from generation import compliance

        channels = (compliance.load_asset_record(asset_slug) or {}).get("channels") or ()
        return frozenset(
            str(c.get("platform") or "").strip().lower() for c in channels if isinstance(c, dict)
        )
    except Exception:  # noqa: BLE001 - unknown channels: platform-scoped tracks are refused
        return None


def platform_allowed(track: dict[str, Any], asset_slug: str) -> bool:
    """
    May this brand use a track whose licence names the platforms it covers?

    Operator 2026-10-26: Meta's Sound Collection is the library Instagram and
    Facebook clear for brands, and its licence covers Meta's products ONLY --
    a render carrying it must never reach TikTok or YouTube. One video is
    cross-posted to every channel its format allows, so the rule is about the
    BRAND, conservatively: a track with a `platforms` list is eligible only
    when every channel the brand has is on that list. A track with no list is
    unrestricted (Mixkit). An unreadable record refuses a restricted track.
    """
    t_platforms = track.get("platforms")
    if not t_platforms:
        return True
    allowed = {str(x).strip().lower() for x in t_platforms}
    platforms = _asset_platforms(asset_slug)
    return bool(platforms) and platforms <= allowed


#: The machine-written overlay `ops/audio_library.py` fills from Soundza and
#: Openverse (2026-11-21). Its tracks join the library; a brand it lists plays
#: ITS moods instead of the curated ones, as long as one of them is on disk.
OVERLAY = REPO / "config" / "assets" / "music_sourced.yaml"


def _overlay() -> dict[str, Any]:
    try:
        return yaml.safe_load(OVERLAY.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}


def _tracks_in(rows: Any, moods: set[str], root: pathlib.Path, asset_slug: str) -> list[Track]:
    out = []
    for t in rows or ():
        if t.get("mood") in moods and t.get("license_url") and platform_allowed(t, asset_slug):
            path = root / str(t["file"])
            if path.is_file():
                out.append(Track(str(t["id"]), path, str(t["mood"]), float(t.get("seconds") or 0)))
    return out


def tracks_for(asset_slug: str) -> list[Track]:
    """
    The tracks this brand may use, present on disk, in manifest order.

    The overlay wins when it names moods for this brand AND at least one of its
    tracks is on disk; otherwise the curated `music.yaml` set plays, so a
    half-filled overlay can never leave a brand silent.
    """
    cfg = _config()
    overlay = _overlay()
    root = REPO / str(cfg.get("music_dir") or "creatives/music")
    rows = [*(cfg.get("tracks") or ()), *(overlay.get("tracks") or ())]
    sourced = set((overlay.get("brands") or {}).get(asset_slug) or ())
    if sourced:
        chosen = _tracks_in(rows, sourced, root, asset_slug)
        if chosen:
            return chosen
    moods = set((cfg.get("brands") or {}).get(asset_slug) or ())
    return _tracks_in(rows, moods, root, asset_slug)


def pick(asset_slug: str, seed: str, duration_s: float) -> tuple[Track, float] | None:
    """(track, start second) for this video, or None when the brand has none."""
    tracks = tracks_for(asset_slug)
    if not tracks:
        return None
    h = int(hashlib.sha256(f"music:{asset_slug}:{seed}".encode()).hexdigest(), 16)
    track = tracks[h % len(tracks)]
    # Skip the intro bars (most tracks open quietly) and never run off the end.
    span = max(0.0, track.seconds - duration_s - 8.0)
    start = 6.0 + (h >> 64) % max(1, int(span)) if span > 1 else 0.0
    return track, float(start)


def instagram_audio_name(asset_slug: str) -> str | None:
    """The name for a Reel's own sound when the catalogue is unavailable, or None."""
    name = ((_config().get("instagram_audio_names") or {}).get(asset_slug) or "").strip()
    return name or None


def _ffmpeg() -> tuple[str, str]:
    from ops.install_ffmpeg import FFMPEG, FFPROBE

    return str(FFMPEG), str(FFPROBE)


def _probe(path: pathlib.Path) -> tuple[float, bool, float]:
    """(duration, has an audio stream, mean volume dB)."""
    ffmpeg, ffprobe = _ffmpeg()
    info = json.loads(subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "stream=codec_type:format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True, timeout=60, env=ffmpeg_env()).stdout)
    duration = float(info.get("format", {}).get("duration") or 0)
    has_audio = any(s.get("codec_type") == "audio" for s in info.get("streams", []))
    mean = -91.0
    if has_audio:
        err = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path), "-vn", "-af", "volumedetect", "-f", "null", "-"],
                             capture_output=True, text=True, timeout=120, env=ffmpeg_env()).stderr
        for line in err.splitlines():
            if "mean_volume:" in line:
                try:
                    mean = float(line.split("mean_volume:")[1].split("dB")[0])
                except ValueError:
                    pass
    return duration, has_audio, mean


def add(video: pathlib.Path, out: pathlib.Path, *, asset_slug: str, seed: str) -> dict[str, Any] | None:
    """
    Write `video` with a soundtrack to `out`. Returns what was used, or None
    (no tracks for this brand, or the mix failed -- logged, never raised).
    """
    try:
        duration, has_audio, mean = _probe(video)
        chosen = pick(asset_slug, seed, duration)
        if chosen is None or duration <= 0:
            return None
        track, start = chosen
        cfg = _config()
        replaced = asset_slug in set(cfg.get("music_only") or ())
        bed = has_audio and mean > SILENT_DB and not replaced
        gain = float(cfg.get("bed_gain_db", -15) if bed else cfg.get("solo_gain_db", -3))
        fin, fout = float(cfg.get("fade_in_s", 0.4)), float(cfg.get("fade_out_s", 1.2))
        music = (f"[1:a]atrim=0:{duration:.3f},asetpts=PTS-STARTPTS,"
                 f"afade=t=in:st=0:d={fin},afade=t=out:st={max(0.0, duration - fout):.3f}:d={fout},"
                 f"volume={gain}dB,aformat=sample_rates=48000:channel_layouts=stereo")
        if bed:
            graph = (f"{music}[m];[0:a]aformat=sample_rates=48000:channel_layouts=stereo[v];"
                     f"[v][m]amix=inputs=2:duration=first:dropout_transition=0:normalize=0[a]")
        else:
            graph = f"{music}[a]"
        ffmpeg, _ = _ffmpeg()
        out.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(video), "-ss", f"{start:.2f}", "-i", str(track.path),
                        "-filter_complex", graph, "-map", "0:v", "-map", "[a]", "-c:v", "copy",
                        "-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-shortest", "-movflags", "+faststart",
                        str(out)], check=True, capture_output=True, timeout=300, env=ffmpeg_env())
        return {"track": track.id, "mood": track.mood, "start_s": round(start, 2),
                "mode": "bed" if bed else "solo", "gain_db": gain,
                "source_audio": "dropped" if replaced and has_audio else "kept" if bed else "none"}
    except Exception as exc:  # noqa: BLE001 -- a soundtrack is never worth a lost post
        log.warning("soundtrack: none added to %s (%s: %s)", video.name, type(exc).__name__, exc)
        return None
