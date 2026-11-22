"""
Fill the soundtrack / beat-SFX library from Soundza and Openverse (2026-11-21).

    # look before adding anything (no download, no key needed)
    .venv\\Scripts\\python.exe -m ops.audio_library search --source soundza --kind music --query "upbeat playful acoustic"
    .venv\\Scripts\\python.exe -m ops.audio_library search --source openverse --kind sfx --query "whoosh"

    # download the best N that pass every gate, record them, give them to brands
    .venv\\Scripts\\python.exe -m ops.audio_library add --source soundza --kind music --mood sz-lively \\
        --query "energetic upbeat pop" --count 4 --brands word-match,blitzmate
    .venv\\Scripts\\python.exe -m ops.audio_library add --source openverse --kind sfx --cue transition \\
        --query "swoosh" --count 2 --brands blitzmate

    # generate with Soundza (free key; 250 SFX/week, 8 music tracks/week)
    .venv\\Scripts\\python.exe -m ops.audio_library generate --kind sfx --cue hook \\
        --prompt "soft bright pop, short, clean" --brands e4-chess-trainer
    .venv\\Scripts\\python.exe -m ops.audio_library generate --kind music --mood sz-calm \\
        --prompt "calm warm piano and soft pads, focused, gentle" --seconds 90 --brands e4-chess-trainer

    .venv\\Scripts\\python.exe -m ops.audio_library list

WHERE THINGS GO. Files: `creatives/music/<mood>/` and `creatives/sfx/<cue>/`,
next to the Mixkit ones. Licence rows: `config/assets/music_sourced.yaml` and
`config/assets/sfx_sourced.yaml` -- machine-written overlays, so the curated,
commented `music.yaml` / `sfx.yaml` are never rewritten. A brand listed in an
overlay plays the overlay's sounds FROM THE NEXT RENDER ON, falling back to its
curated set whenever the overlay resolves to nothing on disk
(`generation/soundtrack.py`, `generation/sfx.py`).

THE GATES, all before a row is written:
  * licence: Soundza Standard License, or Openverse CC0 / Public Domain Mark only
    (`connectors/audio_sources.py` says why);
  * words: nothing casino-coded (every brand record forbids jackpot/coin
    imagery, and a sound can say it as surely as a word -- `sfx.yaml`'s header),
    and music beds are instrumental (a sung lyric under a caption competes with it);
  * length: music long enough to seek into; each SFX cue short enough to land
    on its beat;
  * the file itself: it must decode and must not be silent (ffmpeg), and it is
    loudness-normalised (music -14 LUFS, effects peak -1 dBFS) so a new track
    sits at the level the gains in music.yaml / sfx.yaml were tuned for.
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import pathlib
import re
import subprocess
import sys
import tempfile
from typing import Any

import yaml

from connectors.audio_sources import (
    AudioSourceError,
    Candidate,
    Openverse,
    Soundza,
    SOUNDZA_LICENSE,
    SOUNDZA_LICENSE_URL,
)
from ops.child_env import ffmpeg_env

REPO = pathlib.Path(__file__).resolve().parent.parent
MUSIC_OVERLAY = REPO / "config" / "assets" / "music_sourced.yaml"
SFX_OVERLAY = REPO / "config" / "assets" / "sfx_sourced.yaml"
MUSIC_DIR = REPO / "creatives" / "music"
SFX_DIR = REPO / "creatives" / "sfx"

CUES = ("hook", "transition", "payoff", "cta")

#: Longest acceptable effect per cue, seconds. A hit that rings past its beat
#: smears into the next one.
CUE_MAX_SECONDS = {"hook": 2.0, "transition": 1.5, "payoff": 3.0, "cta": 3.0}
#: Music must be long enough for `soundtrack.pick` to skip the intro and seek.
MUSIC_MIN_SECONDS = 45.0

#: Casino-coded words, refused in a sound's title/tags/description. Matched as
#: whole words. Mirrors the exclusions `sfx.yaml` made by hand for Mixkit.
BLOCKED_WORDS = (
    "casino", "slot", "slots", "jackpot", "coin", "coins", "payout", "cash",
    "money", "bet", "betting", "gamble", "gambling", "poker", "roulette", "vegas",
    "chips", "bling", "win", "winner", "winning", "wins", "prize", "reward",
    "lottery", "bonus", "cha-ching", "kaching", "register",
)
#: Music beds are instrumental.
VOCAL_WORDS = ("vocal", "vocals", "singing", "singer", "lyrics", "rap", "choir", "voice", "speech", "spoken")

LOUDNORM_MUSIC = "loudnorm=I=-14:TP=-1.5:LRA=11"


def blocked_reason(c: Candidate, kind: str) -> str | None:
    """Why this candidate must not enter the library, or None."""
    words = set(re.findall(r"[a-z][a-z\-]*", c.text()))
    hit = sorted(words & set(BLOCKED_WORDS))
    if hit:
        return f"casino-coded words: {', '.join(hit)}"
    if kind == "music":
        vocal = sorted(words & set(VOCAL_WORDS))
        if vocal:
            return f"not instrumental: {', '.join(vocal)}"
        if c.seconds and c.seconds < MUSIC_MIN_SECONDS:
            return f"too short for a bed ({c.seconds:.0f}s < {MUSIC_MIN_SECONDS:.0f}s)"
    return None


def cue_too_long(c: Candidate, cue: str) -> bool:
    return bool(c.seconds) and c.seconds > CUE_MAX_SECONDS[cue]


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


def _ffmpeg() -> tuple[str, str]:
    from ops.install_ffmpeg import FFMPEG, FFPROBE

    return str(FFMPEG), str(FFPROBE)


def probe(path: pathlib.Path) -> tuple[float, float]:
    """(duration s, max volume dB). Raises when the file does not decode."""
    ffmpeg, ffprobe = _ffmpeg()
    info = json.loads(subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        capture_output=True, text=True, check=True, timeout=60, env=ffmpeg_env()).stdout)
    duration = float(info.get("format", {}).get("duration") or 0)
    err = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path), "-vn", "-af", "volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True, timeout=120, env=ffmpeg_env()).stderr
    peak = -91.0
    for line in err.splitlines():
        if "max_volume:" in line:
            peak = float(line.split("max_volume:")[1].split("dB")[0])
    return duration, peak


def normalise(raw: bytes, dest: pathlib.Path, kind: str) -> tuple[float, float]:
    """Decode, gate and loudness-normalise into an mp3 at `dest`. -> (seconds, peak dB)."""
    ffmpeg, _ = _ffmpeg()
    with tempfile.TemporaryDirectory() as tmp:
        src = pathlib.Path(tmp) / "in.bin"
        src.write_bytes(raw)
        seconds, peak = probe(src)
        if seconds <= 0:
            raise AudioSourceError("file has no duration (does not decode)")
        if peak < -45:
            raise AudioSourceError(f"file is near-silent (peak {peak:.1f} dB)")
        if kind == "music":
            af = LOUDNORM_MUSIC
        else:
            af = f"volume={-1.0 - peak:.2f}dB"  # peak-normalise effects to -1 dBFS
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run([ffmpeg, "-v", "error", "-y", "-i", str(src), "-vn", "-af", af,
                        "-ar", "48000", "-ac", "2", "-c:a", "libmp3lame", "-b:a", "192k", str(dest)],
                       check=True, capture_output=True, timeout=300, env=ffmpeg_env())
    return probe(dest)


# ---------------------------------------------------------------------------
# Overlays
# ---------------------------------------------------------------------------


def _load(path: pathlib.Path) -> dict[str, Any]:
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except OSError:
        return {}


_HEADER = (
    "# MACHINE-WRITTEN by ops/audio_library.py -- edit with that tool, not by hand.\n"
    "# Overlay on {base}: every row records the licence the file was downloaded\n"
    "# under. A brand listed under `brands` plays these from the next render on,\n"
    "# falling back to {base} when none of its overlay files are on disk.\n"
)


def _save(path: pathlib.Path, data: dict[str, Any], base: str) -> None:
    path.write_text(_HEADER.format(base=base) + yaml.safe_dump(data, sort_keys=False, allow_unicode=True),
                    encoding="utf-8")


def record(kind: str, row: dict[str, Any], brands: list[str]) -> None:
    """Append a licence row and give it to brands. Idempotent per id."""
    if kind == "music":
        data = _load(MUSIC_OVERLAY)
        rows = data.setdefault("tracks", [])
        if not any(r.get("id") == row["id"] and r.get("mood") == row["mood"] for r in rows):
            rows.append(row)
        for b in brands:
            moods = data.setdefault("brands", {}).setdefault(b, [])
            if row["mood"] not in moods:
                moods.append(row["mood"])
        _save(MUSIC_OVERLAY, data, "music.yaml")
    else:
        data = _load(SFX_OVERLAY)
        rows = data.setdefault("sounds", [])
        # Keyed on (cue, id), as `sfx.palette` is: one sound may serve two cues.
        if not any(r.get("id") == row["id"] and r.get("cue") == row["cue"] for r in rows):
            rows.append(row)
        for b in brands:
            cues = data.setdefault("brands", {}).setdefault(b, {})
            ids = cues.setdefault(row["cue"], [])
            if row["id"] not in ids:
                ids.append(row["id"])
        _save(SFX_OVERLAY, data, "sfx.yaml")


def _row(c: Candidate, kind: str, slot: str, rel: str, seconds: float) -> dict[str, Any]:
    row: dict[str, Any] = {
        "id": f"{'sz' if c.source == 'soundza' else 'ov'}-{c.source_id[:12]}",
        "file": rel,
        ("mood" if kind == "music" else "cue"): slot,
        "seconds": round(seconds, 2),
        "title": c.title,
        "source": c.source,
        "source_url": c.page_url,
        "license": c.license,
        "license_url": c.license_url,
        "fetched": dt.date.today().isoformat(),
    }
    if c.creator:
        row["creator"] = c.creator
    if c.generated:
        row["ai_generated"] = True
    return row


def ingest(c: Candidate, raw: bytes, kind: str, slot: str, brands: list[str]) -> dict[str, Any]:
    base = MUSIC_DIR if kind == "music" else SFX_DIR
    stem = f"{'sz' if c.source == 'soundza' else 'ov'}-{c.source_id[:12]}"
    rel = f"{slot}/{stem}.mp3"
    seconds, _peak = normalise(raw, base / rel, kind)
    if kind == "sfx" and seconds > CUE_MAX_SECONDS[slot] + 0.25:
        (base / rel).unlink(missing_ok=True)
        raise AudioSourceError(f"{seconds:.2f}s is too long for a {slot} cue")
    if kind == "music" and seconds < MUSIC_MIN_SECONDS:
        (base / rel).unlink(missing_ok=True)
        raise AudioSourceError(f"{seconds:.0f}s is too short for a bed")
    row = _row(c, kind, slot, rel, seconds)
    record(kind, row, brands)
    return row


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def _search(source: str, kind: str, query: str, n: int, cue: str | None) -> list[Candidate]:
    if source == "soundza":
        filters: dict[str, Any] = {}
        if kind == "music":
            filters.update(good_for="background_bed", vocals="none", min_duration=int(MUSIC_MIN_SECONDS))
        else:
            filters["max_duration"] = CUE_MAX_SECONDS[cue or "payoff"]
        try:
            return Soundza().search(query, kind="music" if kind == "music" else "sound_effect",
                                    per_page=n, **filters)
        except AudioSourceError:
            # A filter value the API rejects must not cost the whole search.
            return Soundza().search(query, kind="music" if kind == "music" else "sound_effect", per_page=n)
    return Openverse().search(query, length="medium,long" if kind == "music" else "shortest,short", page_size=n)


def cmd_search(a: argparse.Namespace) -> int:
    for c in _search(a.source, a.kind, a.query, a.limit, a.cue):
        why = blocked_reason(c, a.kind) or (
            f"too long for {a.cue}" if a.kind == "sfx" and a.cue and cue_too_long(c, a.cue) else None)
        mark = "REFUSE " + why if why else "ok"
        ai = " [AI]" if c.generated else ""
        print(f"{c.source}:{c.source_id}  {c.seconds:6.1f}s  {c.title[:60]}{ai}  ({c.license})  -> {mark}")
        print(f"      {c.page_url}")
    return 0


def _slot(a: argparse.Namespace) -> str:
    if a.kind == "music":
        if not a.mood:
            sys.exit("--mood is required for music (an existing mood or a new one, e.g. sz-calm)")
        return a.mood
    if a.cue not in CUES:
        sys.exit(f"--cue must be one of {CUES}")
    return a.cue


def _brands(a: argparse.Namespace) -> list[str]:
    return [b.strip() for b in (a.brands or "").split(",") if b.strip()]


def cmd_add(a: argparse.Namespace) -> int:
    slot = _slot(a)
    added = 0
    if a.ids:
        # Exact sounds a person chose (Soundza page slug or id). Same gates.
        if a.source != "soundza":
            sys.exit("--id is supported for --source soundza")
        candidates = [Soundza().get(i) for i in a.ids]
        a.count = len(candidates)
    elif a.query:
        candidates = _search(a.source, a.kind, a.query, max(a.count * 4, 10), a.cue)
    else:
        sys.exit("give --query or --id")
    for c in candidates:
        if added >= a.count:
            break
        why = blocked_reason(c, a.kind) or (
            f"too long for {slot}" if a.kind == "sfx" and cue_too_long(c, slot) else None)
        if why:
            print(f"skip {c.source_id}: {why}")
            continue
        try:
            raw = Soundza().download(c.source_id) if c.source == "soundza" else Openverse().download(c)
            row = ingest(c, raw, a.kind, slot, _brands(a))
        except AudioSourceError as exc:
            print(f"skip {c.source_id}: {exc}")
            if "soundza_api_key" in str(exc):
                return 2
            continue
        added += 1
        print(f"added {row['id']}  {row['seconds']}s  {row['title'][:60]}  -> {row['file']}")
    print(f"{added} added (wanted {a.count})")
    return 0 if added else 1


def cmd_generate(a: argparse.Namespace) -> int:
    slot = _slot(a)
    sz = Soundza()
    if a.kind == "sfx":
        outs = sz.generate_sfx(a.prompt, seconds=min(a.seconds or 1.5, CUE_MAX_SECONDS[slot]), takes=a.takes)
    else:
        outs = sz.generate_music(a.prompt, seconds=a.seconds or 90, mood=a.mood_hint, bpm=a.bpm)
    for take_id, url, raw in outs:
        c = Candidate(source="soundza", source_id=f"gen{take_id}", title=a.prompt[:80],
                      seconds=0.0, download_url=None, page_url=url,
                      license=SOUNDZA_LICENSE, license_url=SOUNDZA_LICENSE_URL, generated=True)
        try:
            row = ingest(c, raw, a.kind, slot, _brands(a))
        except AudioSourceError as exc:
            print(f"skip take {take_id}: {exc}")
            continue
        print(f"added {row['id']}  {row['seconds']}s  (AI-generated) -> {row['file']}")
    return 0


def cmd_list(_a: argparse.Namespace) -> int:
    for path, key in ((MUSIC_OVERLAY, "tracks"), (SFX_OVERLAY, "sounds")):
        data = _load(path)
        print(f"== {path.name}: {len(data.get(key) or [])} rows")
        for b, v in (data.get("brands") or {}).items():
            print(f"   {b}: {v}")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ops.audio_library", description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("search", "add", "generate"):
        s = sub.add_parser(name)
        s.add_argument("--kind", choices=("music", "sfx"), required=True)
        s.add_argument("--mood")
        s.add_argument("--cue", choices=CUES)
        if name != "generate":
            s.add_argument("--source", choices=("soundza", "openverse"), required=True)
            s.add_argument("--query", required=(name == "search"))
        if name == "search":
            s.add_argument("--limit", type=int, default=15)
        if name == "add":
            s.add_argument("--count", type=int, default=3)
            s.add_argument("--id", dest="ids", action="append",
                           help="exact Soundza sound (page slug or id); repeatable")
        if name == "generate":
            s.add_argument("--prompt", required=True)
            s.add_argument("--seconds", type=float)
            s.add_argument("--takes", type=int, default=1)
            s.add_argument("--bpm", type=int)
            s.add_argument("--mood-hint", dest="mood_hint")
        if name != "search":
            s.add_argument("--brands", help="comma-separated asset slugs that play this from now on")
    sub.add_parser("list")
    a = p.parse_args(argv)
    return {"search": cmd_search, "add": cmd_add, "generate": cmd_generate, "list": cmd_list}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
