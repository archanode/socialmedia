"""
The real game running on the phone, frame by frame, in a generated clip.

THE OPERATOR SUPPLIED THE RECORDINGS, 2026-09-20, after this system said it
could not do video honestly: "i have created screen videos for the Gin rummy,
word match and clickbid ... so you can use these as the content on the phones in
any video / story / reel you create."

WHY THIS IS NOT THE HARD PROBLEM IT LOOKED LIKE. The earlier position was that
placing a capture onto a moving phone needs motion tracking, which this project
does not have. That was true of TRACKING and false of the actual problem: every
frame of the generated clip carries the magenta key, so every frame can be
solved INDEPENDENTLY by exactly the same code that solves a still. The phone
moving is not an obstacle -- it is re-measured 24 times a second.

What that buys, and what it costs:

  * NO TRACKER, no drift, no re-acquisition after an occlusion. A frame where
    the phone is hidden simply has no key in it and is left alone.
  * The corners WOBBLE, because each frame is measured from its own antialiased
    edge. Untreated that reads as the screen vibrating inside the phone, which
    is worse than a slightly soft placement. Smoothed below.
  * It is not free: about 190ms per 1080x1920 frame, so roughly 22 seconds of
    work for a 5-second clip. Real, and cheap against a re-roll.

NOT FLIPPED, and it is the same guarantee as the still path because it is
literally the same function. `gameplay._corners` sorts by angle around the
centroid and pins a known start, which is unflippable at any tilt; this module
calls it per frame and smooths the result. The operator asked for this twice,
for stills and again for video, so it is tested twice.
"""

from __future__ import annotations

import json
import pathlib
import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable, Sequence

import numpy as np
from PIL import Image

from generation import gameplay
from ops.child_env import ffmpeg_env
from ops.install_ffmpeg import FFMPEG, FFPROBE

__all__ = [
    "ClipRepair",
    "ClipUnreadable",
    "repair_clip",
    "substitute_with_recording",
    "unfilled_frame_share",
    "NoScreenInClip",
    "RecordingNotReviewed",
    "place_gameplay_clip",
    "recording_for",
    "segment_for",
    "reframe",
    "trim",
]

#: How strongly each frame's own measurement pulls the smoothed corner.
#:
#: An exponential average rather than a centred window, because a centred one
#: needs the whole clip's corners before it can place the first frame -- two
#: passes over the video for a smoothing benefit a causal filter already gets.
#: At 0.45 the lag is under two frames, which is beneath perception at 24fps,
#: and the wobble is gone.
_SMOOTHING = 0.45

#: A clip where fewer than this share of frames contain a screen is not a clip
#: with a phone in it. See `place_gameplay_clip` for why that is a refusal.
_MIN_FRAMES_WITH_SCREEN = 0.5


class ClipUnreadable(RuntimeError):
    """ffprobe could not describe the clip or the recording."""


class RecordingNotReviewed(RuntimeError):
    """
    The asset has a screen recording but no APPROVED WINDOW inside it.

    WHY THIS IS A REFUSAL AND NOT A DEFAULT OF "USE THE WHOLE THING", found by
    watching the three recordings the operator supplied on 2026-09-20:

      * Gin Rummy Super's carries a VIDEO POKER PAYTABLE -- Royal Flush down to
        Jacks or Better -- with "TOTAL BET 500" on screen, and a store page of
        flash sales. That asset's own record says it must never imply
        "wagering, betting, staking" or "that GRS is a casino". Publishing those
        seconds as the content of its own advert would violate the brand's
        compliance rules from inside the product.
      * Word Match's opens on a daily-gift coin ladder and a lobby of staked
        entry tiers before it reaches gameplay.
      * ClickBid's is clean end to end.

    A recording is a whole app session, so most of one is not the part you would
    advertise. Defaulting to "all of it" would have shipped the paytable.
    """


class NoScreenInClip(RuntimeError):
    """
    The clip carries no key-coloured screen in enough of its frames.

    Same meaning as `gameplay.ScreenNotFound` on the still lane: the model drew
    its own screen, or no phone at all. Stochastic, so worth re-rolling, and
    never something to ignore -- ignoring it publishes the invented screen.
    """


@dataclass(frozen=True)
class _Stream:
    width: int
    height: int
    fps: float
    frames: int


def _probe(path: pathlib.Path) -> _Stream:
    """Width, height, frame rate and frame count, from ffprobe."""
    result = subprocess.run(
        [
            str(FFPROBE), "-v", "error", "-select_streams", "v:0",
            "-show_entries", "stream=width,height,r_frame_rate,nb_frames",
            "-show_entries", "format=duration", "-of", "json", str(path),
        ],
        capture_output=True, text=True, timeout=120,
        env=ffmpeg_env(),
    )
    if result.returncode != 0:
        raise ClipUnreadable(f"ffprobe failed on {path.name}: {result.stderr[:300]}")
    payload = json.loads(result.stdout or "{}")
    streams = payload.get("streams") or []
    if not streams:
        raise ClipUnreadable(f"{path.name} has no video stream")
    stream = streams[0]
    numerator, _, denominator = str(stream.get("r_frame_rate", "24/1")).partition("/")
    fps = float(numerator) / float(denominator or 1)
    # `nb_frames` is absent from plenty of containers, so duration x fps is the
    # fallback rather than the other way round -- a count that is present is
    # exact, and one computed from a float duration is not.
    frames = int(stream.get("nb_frames") or 0)
    if not frames:
        duration = float((payload.get("format") or {}).get("duration") or 0.0)
        frames = int(duration * fps)
    return _Stream(int(stream["width"]), int(stream["height"]), fps, frames)


def recording_for(content_item_id: int, asset_slug: str) -> pathlib.Path | None:
    """
    This asset's screen recording, or None if it has none.

    Looks in the `video/` folder beside the stills, which is where the operator
    put them. Deterministic when there is more than one, on the same seed rule
    as every other creative choice: a regenerated post shows the run that was
    approved.
    """
    config = gameplay.gameplay_config(asset_slug)
    if config is None:
        return None
    folder = config.directory / "video"
    if not folder.is_dir():
        return None
    segment = segment_for(content_item_id, asset_slug)
    return folder / segment.file if segment is not None else None


def can_fill_screens(asset_slug: str | None) -> bool:
    """
    Could an art-directed VIDEO for this asset be built at all?

    False only for an asset that declares `gameplay` (so every phone in its
    videos must show the real game) and has no approved recording under its
    `video/` folder -- the exact condition `pipeline._refuse_video_without_
    recording` refuses on. Asking it BEFORE the Art Director call is the point
    (2026-11-21): that refusal sat after a paid Opus brief, the item stayed
    `planned`, and every 30-minute tick re-briefed it. Blitzmate item 872 was
    briefed 91 times ($60.78) and four others cost $77 more, for videos that
    could never be built -- Blitzmate's and E4's only footage lives in the cut
    lane's `recordings_dir`, cropped there to keep stake captions off screen,
    and is deliberately NOT a phone-fill source.

    True for an asset without a gameplay block, and on any config error: this
    is a routing question, and an unreadable record is the refusal's to report.
    """
    if not asset_slug:
        return True
    try:
        if gameplay.gameplay_config(asset_slug) is None:
            return True
        return segment_for(0, asset_slug) is not None
    except Exception:  # noqa: BLE001 - routing never raises; the refusal reports
        return True


def segment_for(content_item_id: int, asset_slug: str):
    """
    Which approved SEGMENT this post uses. None when the asset has none.

    ONLY REVIEWED SEGMENTS ARE SELECTABLE. The folder is the operator's drop box
    and the config is the review; picking from the folder would have chosen the
    paid prize wheel the moment it was added, because nothing about a filename
    says what is inside it.

    Deterministic per item on the same rule as every other creative choice, and
    selecting across SEGMENTS rather than files is what turns one 88-second
    tutorial into several distinct posts.
    """
    import hashlib

    config = gameplay.gameplay_config(asset_slug)
    if config is None:
        return None
    folder = config.directory / "video"
    approved = tuple(
        s for s in config.video_segments if (folder / s.file).is_file()
    )
    if not approved:
        return None
    seed = int.from_bytes(
        hashlib.sha256(f"{asset_slug}:video:{content_item_id}".encode()).digest()[:8],
        "big",
    )
    return approved[seed % len(approved)]


def approved_segments(asset_slug: str) -> list[tuple[pathlib.Path, tuple[float, float]]]:
    """
    Every approved `(recording, (from, to))` this asset has, files present.

    The pool a swapped shot is cut from (`repair_clip`'s `substitute_pool`).
    Only reviewed segments, for `segment_for`'s reason: the folder is the drop
    box and the config is the review.
    """
    config = gameplay.gameplay_config(asset_slug)
    if config is None:
        return []
    folder = config.directory / "video"
    return [
        (folder / s.file, (s.start, s.end))
        for s in config.video_segments
        if (folder / s.file).is_file()
    ]


def trim(
    recording: pathlib.Path,
    out_path: pathlib.Path,
    *,
    start: float,
    seconds: float,
) -> pathlib.Path:
    """
    Cut `seconds` from `start` of an approved recording.

    THE FIRST THING THAT TOUCHES THE BYTES, so no unapproved second reaches an
    encoder, a gate, a panel or a signature. Two of the nine recordings the
    operator supplied are paid prize wheels; a lane that trimmed later would
    have them in memory the whole way down.

    Re-encoded rather than stream-copied. A copy can only cut on a keyframe, so
    it would silently move the start of the window -- and the whole point of the
    window is that its edges were chosen by somebody watching.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(
        [
            str(FFMPEG), "-v", "error", "-y",
            "-ss", f"{start:.3f}", "-i", str(recording),
            "-t", f"{seconds:.3f}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
            "-an", str(out_path),
        ],
        capture_output=True, text=True, timeout=600,
        env=ffmpeg_env(),
    )
    if result.returncode != 0 or not out_path.is_file():
        raise ClipUnreadable(
            f"could not trim {recording.name} at {start:.1f}s: "
            f"{result.stderr[:300]}"
        )
    return out_path


#: Where the footage band sits vertically, as a fraction of the frame.
#:
#: Slightly ABOVE centre, because the space under it carries the CTA and the
#: space over it carries the hook, and a hook is heavier than a call to action.
#: Optically centring the band means putting it a little high of the geometric
#: middle.
_BAND_CENTRE_RATIO = 0.46

#: Type sizes as fractions of frame height. A reel is watched at thumbnail size
#: on a phone, so these are large; the playbook's legibility floor is a reader
#: whose first language is not English on a low-end Android.
_HOOK_SIZE_RATIO = 0.042
_CTA_SIZE_RATIO = 0.030


def reframe(
    clip: pathlib.Path,
    out_path: pathlib.Path,
    *,
    width: int,
    height: int,
    ground: str = "#101014",
    hook: str | None = None,
    cta: str | None = None,
    font_path: pathlib.Path | None = None,
) -> pathlib.Path:
    """
    Put a landscape clip into a vertical frame that looks designed.

    THE PROBLEM THIS SOLVES, and it was visible in the first explainer this
    system cut: a 2.21:1 recording scaled into 9:16 leaves about 60% of the
    canvas black. It publishes correctly and it reads as a letterboxed clip
    somebody forgot to crop, not as a reel.

    So the empty space is given a job. The footage sits in a band slightly above
    centre on the BRAND's ground rather than on black, the hook goes above it
    and the call to action below. That is the standard shape of an explainer
    reel, and here it costs one filter graph rather than a designer.

    NOT CROPPED TO FILL, deliberately. Cropping a 2.21:1 game screen to 9:16
    would throw away two thirds of its width -- which on these recordings is the
    card fan, the deadwood counter and the opponent, i.e. the entire subject.
    `assembly._normalise` makes the same choice for the same reason.

    Text goes through `textfile=` with `expansion=none`, copying
    `generation/assembly.py`'s discipline exactly: a hook containing `100%{off}`
    or an apostrophe must not reach the filter graph as syntax. The font is
    copied into the work directory under a plain name for the same reason a
    brand kit path can contain anything.
    """
    out_path.parent.mkdir(parents=True, exist_ok=True)
    work = out_path.parent

    graph_font: str | None = None
    if font_path is not None and pathlib.Path(font_path).is_file():
        graph_font = f"reframe-font{pathlib.Path(font_path).suffix.lower()}"
        shutil.copyfile(font_path, work / graph_font)

    band_y = f"(H-h)*{_BAND_CENTRE_RATIO / 0.5 / 2:.4f}"
    chain = [
        # FIT INSIDE, not "full width": identical for the landscape recordings
        # this was written for, and it stops a PORTRAIT recording (ClickBid's,
        # used by `substitute_with_recording`) overflowing the frame's height.
        f"[0:v]scale=w={width}:h={height}:force_original_aspect_ratio=decrease"
        f":force_divisible_by=2,setsar=1[fg]",
        f"color=c={_ffmpeg_colour(ground)}:s={width}x{height}[bg]",
        # `shortest=1` IS LOAD-BEARING. `color=` is an INFINITE source, so
        # without it the overlay never ends and ffmpeg runs until something
        # kills it -- which is exactly what happened the first time this ran.
        f"[bg][fg]overlay=(W-w)/2:{band_y}:shortest=1[framed]",
    ]

    current = "framed"
    for index, (text, size_ratio, y_expression) in enumerate(
        (
            (hook, _HOOK_SIZE_RATIO, f"h*{_BAND_CENTRE_RATIO}-h*0.16-text_h"),
            (cta, _CTA_SIZE_RATIO, f"h*{_BAND_CENTRE_RATIO}+h*0.16"),
        )
    ):
        if not (text or "").strip():
            continue
        size = int(height * size_ratio)
        # WRAPPED HERE, because `drawtext` does not wrap and does not clip: a
        # line wider than the frame simply runs off both edges. The first reel
        # this produced lost the first and last words of its hook that way.
        #
        # Measured with the REAL font at the REAL size through Pillow, rather
        # than estimated from a characters-per-line guess -- a display face's
        # advance widths are its own business, and "Knock with deadwood under
        # 10." is 31 characters that do not fit where 31 narrower ones would.
        wrapped = _wrap_to_width(
            text.strip(),
            font_path=font_path,
            size=size,
            max_width=int(width * 0.88),
        )
        name = f"reframe-text-{index}.txt"
        (work / name).write_text(wrapped, encoding="utf-8")
        options = [
            f"textfile={name}",
            "expansion=none",
            "fontcolor=white",
            f"fontsize={size}",
            "borderw=3",
            "bordercolor=black@0.85",
            # NEGATIVE, and it is a fact about display faces rather than a
            # preference. `drawtext` leads each line by the font's own line
            # height, and a face like Luckiest Guy reserves room for accents and
            # descenders that a headline in caps never uses -- so three wrapped
            # lines came out spread across the whole upper third with gaps twice
            # the height of the letters. Pulling the leading back in is what
            # makes a wrapped hook read as one block of type.
            f"line_spacing=-{int(size * 0.22)}",
            "x=(w-text_w)/2",
            f"y={y_expression}",
        ]
        if graph_font is not None:
            options.insert(1, f"fontfile={graph_font}")
        chain.append(f"[{current}]drawtext=" + ":".join(options) + f"[t{index}]")
        current = f"t{index}"

    result = subprocess.run(
        [
            str(FFMPEG), "-v", "error", "-y", "-i", str(clip),
            "-filter_complex", ";".join(chain), "-map", f"[{current}]",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", "-an",
            str(out_path),
        ],
        capture_output=True, text=True, timeout=900, cwd=str(work),
        env=ffmpeg_env(),
    )
    if result.returncode != 0 or not out_path.is_file():
        raise ClipUnreadable(
            f"could not reframe {clip.name}: {result.stderr[:400]}"
        )
    return out_path


def _wrap_to_width(
    text: str,
    *,
    font_path: pathlib.Path | None,
    size: int,
    max_width: int,
) -> str:
    """
    Break `text` into lines that fit `max_width`, measured with the real font.

    Falls back to Pillow's default face when the kit has none -- a fallback that
    measures SOMETHING is better than one that measures nothing, because the
    failure it prevents is text running off the frame rather than text in the
    wrong face.

    A single word wider than the line is left alone: breaking inside a word
    would be a worse outcome than one long line, and it is the caller's cue that
    the hook is too long for the format rather than something to paper over.
    """
    from PIL import ImageFont

    try:
        font = (
            ImageFont.truetype(str(font_path), size=size)
            if font_path is not None and pathlib.Path(font_path).is_file()
            else ImageFont.load_default(size=size)
        )
    except OSError:
        font = ImageFont.load_default(size=size)

    def width_of(value: str) -> float:
        box = font.getbbox(value)
        return box[2] - box[0]

    lines: list[str] = []
    current = ""
    for word in text.split():
        candidate = f"{current} {word}".strip()
        if current and width_of(candidate) > max_width:
            lines.append(current)
            current = word
        else:
            current = candidate
    if current:
        lines.append(current)
    return chr(10).join(lines)


def _ffmpeg_colour(value: str) -> str:
    """`#RRGGBB` as ffmpeg's `0xRRGGBB`. Anything else is passed through."""
    raw = value.strip()
    return f"0x{raw[1:]}" if raw.startswith("#") and len(raw) == 7 else raw


def clip_has_key_screen(path: pathlib.Path, *, samples: int = 8) -> bool:
    """
    Does this clip carry a keyed screen in most of the frames sampled?

    The per-CLIP sibling of `gameplay.has_key_screen`, and the reason it has to
    exist separately: a cut is a sequence of shots, and a perfectly ordinary one
    mixes phone shots with shots that have no phone in them. Item 89 was four
    keyed clips and two of a physical card table.

    That mix is exactly what made a blanket `shows_gameplay` unusable as the
    repair. Placement raises `NoScreenInClip` on a shot with no key -- correctly,
    since a scene with a little magenta in a corner is not a phone -- so
    flipping the flag for the whole cut would have aborted the variant instead
    of fixing it. Asked per clip, the four get real gameplay and the two are
    left alone, which is the cut the Art Director actually described.

    Uses the same `_MIN_FRAMES_WITH_SCREEN` majority the placement itself
    applies, so a clip this function accepts is a clip placement will accept --
    the two cannot drift into disagreeing about what a screen is.

    Returns False on anything unreadable: a detector that aborts the variant it
    is checking is worse than the defect it looks for.
    """
    try:
        stream = _probe(path)
        seen = hit = 0
        # Spread across the whole shot -- see `_sample_fps`.
        for frame in _frames(path, stream, fps=_sample_fps(stream, samples), count=samples):
            seen += 1
            # `screen_region`, not the strict mask. The renders that come back
            # measure a chroma spread of 41-67 against `_key_mask`'s floor of
            # 80, so this counted keyed shots as "no phone in this one" and
            # placement skipped them -- silently, twice, all the way to live
            # accounts. See `gameplay.screen_region` for why relaxing the
            # colour test here is safe only with the flatness test attached.
            if gameplay.screen_region(frame) is not None:
                hit += 1
        return bool(seen and hit >= _MIN_FRAMES_WITH_SCREEN * seen)
    except Exception:  # noqa: BLE001 - see the docstring
        return False


def _frames(
    path: pathlib.Path,
    stream: _Stream,
    *,
    fps: float,
    count: int,
    start: float = 0.0,
):
    """
    Yield `count` RGB frames from `path`, resampled to `fps`.

    Streamed through a pipe rather than decoded to disk: a 60-second 60fps
    recording is thousands of frames and only the first few seconds are ever
    used, so materialising it would cost gigabytes to read megabytes.

    LOOPED with `-stream_loop -1`, because the recording is a finite take and a
    clip longer than it would otherwise end on a frozen frame. A loop shows the
    game continuing to be played, which is what the shot is claiming.
    """
    command = [
        str(FFMPEG), "-v", "error", "-stream_loop", "-1",
        # `-ss` BEFORE `-i` so ffmpeg seeks rather than decoding and discarding
        # everything up to the mark -- on a 60-second recording that is the
        # difference between a seek and most of a minute of wasted decode.
        *(("-ss", f"{start:.3f}") if start else ()),
        "-i", str(path),
        "-vf", f"fps={fps:.6f}", "-frames:v", str(count),
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    size = stream.width * stream.height * 3
    process = subprocess.Popen(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=ffmpeg_env(),
    )
    try:
        while True:
            raw = process.stdout.read(size)
            if not raw or len(raw) < size:
                return
            yield np.frombuffer(raw, dtype=np.uint8).reshape(
                stream.height, stream.width, 3
            )
    finally:
        process.stdout.close()
        process.wait(timeout=30)


def place_gameplay_clip(
    clip_path: str | pathlib.Path,
    recording_path: str | pathlib.Path,
    out_path: str | pathlib.Path,
    *,
    require_orientation: str | None = "landscape",
    fit: str = "fill",
    window: tuple[float, float] | None = None,
) -> pathlib.Path:
    """
    Composite `recording_path` onto the keyed screen in every frame of `clip_path`.

    `window` is the operator-approved `(from, to)` seconds of the recording, and
    it is REQUIRED -- see `RecordingNotReviewed`. The start is chosen inside it
    deterministically per clip, so two clips in one cut do not open on the same
    second of the game.

    Raises `NoScreenInClip` when too few frames carry a screen, and
    `gameplay.ScreenWrongOrientation` when the phone is held the wrong way for
    this product. Both mean the render ignored the direction.
    """
    clip = pathlib.Path(clip_path)
    recording = pathlib.Path(recording_path)
    destination = pathlib.Path(out_path)
    destination.parent.mkdir(parents=True, exist_ok=True)

    if window is None:
        raise RecordingNotReviewed(
            f"{recording.name} has no approved window. Set "
            f"`gameplay.video.usable_from` and `usable_to` in the asset record "
            f"once somebody has watched it -- a screen recording is a whole app "
            f"session, and most of one is not the part you would advertise."
        )

    clip_stream = _probe(clip)
    recording_stream = _probe(recording)
    total = max(1, clip_stream.frames)

    # WHERE INSIDE THE APPROVED WINDOW THIS CLIP STARTS. Deterministic on the
    # clip's own name, so a regenerated clip replays the same seconds, and so
    # the clips of one cut do not all open on the same frame of the game.
    #
    # Clamped so the playhead plus the clip's length stays inside the window:
    # the recording loops, and a loop that wraps past the approved end would
    # play unapproved seconds.
    import hashlib

    start, end = window
    clip_seconds = total / max(clip_stream.fps, 1.0)
    latest = max(start, end - clip_seconds)
    seed = int.from_bytes(hashlib.sha256(clip.name.encode()).digest()[:4], "big")
    offset = start + (seed % 1000) / 1000.0 * (latest - start)

    encoder = subprocess.Popen(
        [
            str(FFMPEG), "-v", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{clip_stream.width}x{clip_stream.height}",
            "-r", f"{clip_stream.fps:.6f}", "-i", "-",
            # The source clips are silent (REQ-026: no voiceover is wired), so
            # there is no audio to carry and none is invented.
            "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18",
            str(destination),
        ],
        stdin=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env=ffmpeg_env(),
    )

    smoothed: list[tuple[float, float]] | None = None
    placed = 0
    seen = 0
    checked_orientation = False

    try:
        gameplay_frames = _frames(
            recording,
            recording_stream,
            fps=clip_stream.fps,
            count=total,
            start=offset,
        )
        for frame in _frames(clip, clip_stream, fps=clip_stream.fps, count=total):
            seen += 1
            mask = gameplay.screen_region(frame)
            if mask is not None:
                corners = gameplay._corners(mask)
                # EXPONENTIAL SMOOTHING, per corner. Each frame measures its own
                # antialiased edge, so the raw corners jitter by a pixel or two
                # and the screen appears to vibrate inside the phone. Pulling
                # toward the new measurement rather than jumping to it keeps the
                # placement locked to a phone that is genuinely moving while
                # ignoring the measurement noise of one that is not.
                if smoothed is None:
                    smoothed = corners
                else:
                    smoothed = [
                        (
                            previous[0] + _SMOOTHING * (current[0] - previous[0]),
                            previous[1] + _SMOOTHING * (current[1] - previous[1]),
                        )
                        for previous, current in zip(smoothed, corners)
                    ]

                if not checked_orientation:
                    actual = (
                        "landscape" if gameplay._is_landscape(smoothed) else "portrait"
                    )
                    if require_orientation and actual != require_orientation:
                        raise gameplay.ScreenWrongOrientation(
                            f"the phone in this clip is {actual} and this "
                            f"product is used {require_orientation}."
                        )
                    checked_orientation = True

                try:
                    source = next(gameplay_frames)
                except StopIteration:
                    source = None
                if source is not None:
                    frame = _composite(frame, source, smoothed, fit=fit)
                    placed += 1
            encoder.stdin.write(frame.astype(np.uint8).tobytes())
    finally:
        if encoder.stdin:
            encoder.stdin.close()
        encoder.wait(timeout=600)

    # A HANDFUL OF KEYED FRAMES IS NOT A PHONE IN SHOT. A clip where the screen
    # appears in a few frames is one where the model put something magenta in
    # the corner, and placing gameplay into it would be worse than not: the
    # remaining frames would show the invented screen this exists to remove.
    if seen and placed < _MIN_FRAMES_WITH_SCREEN * seen:
        raise NoScreenInClip(
            f"only {placed} of {seen} frames carried a keyed screen. The render "
            f"did not keep a blank phone screen in shot, so there is nowhere to "
            f"put real gameplay for most of the cut."
        )
    return destination


def _composite(
    frame: np.ndarray,
    source: np.ndarray,
    corners: list[tuple[float, float]],
    *,
    fit: str,
) -> np.ndarray:
    """One frame, with the recording warped into its screen."""
    mask = gameplay.screen_region(frame)
    if mask is None:
        # The caller only reaches here for frames that carried a screen, so a
        # None means the smoothing window moved past the end of the shot. Leave
        # the frame alone rather than compositing against an empty mask.
        return frame
    shot = Image.fromarray(source)
    if fit == "contain":
        shot = gameplay._contained(shot, aspect=gameplay._quad_aspect(corners))
    else:
        # Never squashed (operator, 2026-09-29): see `gameplay.aspect_safe`.
        # Judged on the SMOOTHED corners of this frame, not frozen on the first
        # placed frame: that first measurement can be a reflection, and freezing
        # it applied its shape to the whole shot. The smoothing already keeps
        # the crop from jumping between frames.
        shot = gameplay.aspect_safe(shot, corners)

    warped = shot.transform(
        (frame.shape[1], frame.shape[0]),
        Image.PERSPECTIVE,
        gameplay._perspective_coefficients(
            corners,
            [
                (0.0, 0.0),
                (float(shot.width - 1), 0.0),
                (float(shot.width - 1), float(shot.height - 1)),
                (0.0, float(shot.height - 1)),
            ],
        ),
        Image.BILINEAR,
    )

    weights = np.array((0.299, 0.587, 0.114), dtype=np.float32)
    luma = frame.astype(np.float32) @ weights
    baseline = float(np.median(luma[mask])) if mask.any() else 1.0
    shading = np.clip(luma / (baseline or 1.0), 0.35, 1.35)[:, :, None]
    lit = np.clip(np.asarray(warped).astype(np.float32) * shading, 0, 255)
    return np.where(mask[:, :, None], lit, frame.astype(np.float32)).astype(np.uint8)


# ---------------------------------------------------------------------------
# REPAIR, NEVER DISCARD (operator, 2026-09-29)
# ---------------------------------------------------------------------------
#
# "whenever there is a phone present in the reel/story/video to show on the
# phone the screen video from the ones i shared , not distorted , not purple
# screen, no blank screen, and not some random video you generated" -- and then:
# "without having them just discarded and us loosing the generation cost".
#
# Before this, a shot that could not be placed either shipped as drawn (a phone
# whose screen the model invented, which `clip_has_key_screen` reads as "no
# phone in this shot") or refused the whole variant into a paid re-render. Word
# Match item 103 published on 2026-09-25 with both: purple screens throughout
# and an invented screen in its first shot.
#
# The repair costs nothing but local encode time: a shot that cannot show the
# real game ON its phone is replaced by the real game itself -- the same number
# of seconds cut from the asset's approved recording window and framed on the
# brand ground, the explainer lane's look. The cut keeps its length, its other
# shots and every credit already spent, and no frame ships with a screen that
# is not the operator's footage.

#: Share of sampled frames that may still show an unfilled screen after
#: placement. Zero: the rule is "no purple screen", not "not much of one".
_MAX_UNFILLED_SHARE = 0.0


def _sample_fps(stream: "_Stream", samples: int) -> float:
    """
    A resampling rate that spreads `samples` frames across the WHOLE clip.

    Measured 2026-09-29: sampling at a flat 4 fps took the first two seconds of
    a shot and nothing after, so a screen left purple later in the shot passed
    as clean on Word Match item 103. `_frames` reads from the start, so the
    rate is what decides how far into the clip the samples reach.
    """
    seconds = stream.frames / max(stream.fps, 1.0)
    return max(0.05, min(stream.fps, samples / max(seconds, 0.1)))


def unfilled_frame_share(path: pathlib.Path, *, samples: int = 12) -> float:
    """
    Share of sampled frames still showing a flat key-hued (purple/magenta)
    screen. The finished-artifact detector (`gameplay.unfilled_screen_fraction`),
    applied per frame across the whole clip. Returns 0.0 on anything unreadable.
    """
    try:
        stream = _probe(path)
        seen = hit = 0
        for frame in _frames(path, stream, fps=_sample_fps(stream, samples), count=samples):
            seen += 1
            if gameplay.unfilled_screen_fraction(frame) > 0.0:
                hit += 1
        return hit / seen if seen else 0.0
    except Exception:  # noqa: BLE001 -- a detector must not break its caller
        return 0.0


def unplaceable_key_share(path: pathlib.Path, *, samples: int = 12) -> float:
    """
    Share of sampled RAW frames with a purple/magenta screen that placement
    cannot locate -- i.e. frames that would still show it after placement.

    ASKED OF THE RAW RENDER, never of the placed clip, and that is measured
    rather than chosen (2026-09-29): Word Match's own UI -- a pink gingham
    table, pink letter tiles -- reads to the unfilled-screen detector as a flat
    pink field, so asking the question AFTER the game is on the phone flags the
    operator's real footage. Before placement the only thing on the phone is
    what the model drew, so the answer is about the screen and nothing else.
    """
    try:
        stream = _probe(path)
        seen = bad = 0
        for frame in _frames(path, stream, fps=_sample_fps(stream, samples), count=samples):
            seen += 1
            if (
                gameplay.unfilled_screen_fraction(frame) > 0.0
                and gameplay.screen_region(frame) is None
            ):
                bad += 1
        return bad / seen if seen else 0.0
    except Exception:  # noqa: BLE001 -- a detector must not break its caller
        return 0.0


#: How far a screen's APPARENT shape may depart from the recording's before the
#: placement reads as distortion rather than perspective, as a ratio either way.
#:
#: Operator, 2026-09-29, on Word Match item 201: "the video screenshot in the
#: phone distorted". Its last shot is a phone lying almost flat, seen nearly
#: edge-on: corner-to-corner warping is geometrically right there and still
#: squashes the game into a sliver nobody can read. Engineering defaults, set
#: against that shot and against the ordinary in-hand tilt of the same video's
#: first shot, which sits well inside both.
_MAX_APPARENT_SQUASH = 1.7

#: The shortest edge of a pair over its opposite, below which the screen is
#: seen too steeply (strong keystone) to carry legible gameplay.
_MIN_KEYSTONE = 0.45  # 0.65 swapped a good handheld shot (item 267, 0.48-0.70: fingers over the edges)

#: Share of sampled screen frames that must be too steep before the shot is
#: swapped. Half: see `repair_clip` for the transient-frame case that set it.
_MAX_OBLIQUE_SHARE = 0.5


def _too_oblique(corners: list[tuple[float, float]], recording_aspect: float) -> bool:
    top, right, bottom, left = gameplay._edge_lengths(corners)
    if min(top, right, bottom, left) <= 0 or recording_aspect <= 0:
        return True
    apparent = ((top + bottom) / 2) / ((left + right) / 2)
    squash = max(apparent / recording_aspect, recording_aspect / apparent)
    keystone = min(min(top, bottom) / max(top, bottom), min(left, right) / max(left, right))
    return squash > _MAX_APPARENT_SQUASH or keystone < _MIN_KEYSTONE


def oblique_screen_share(
    path: pathlib.Path, recording_path: pathlib.Path, *, samples: int = 12
) -> float:
    """
    Share of sampled RAW frames whose screen is seen too steeply to hold the
    recording without visible distortion. Frames with no locatable screen are
    not counted. Returns 0.0 on anything unreadable.
    """
    try:
        recording = _probe(recording_path)
        recording_aspect = recording.width / max(recording.height, 1)
        stream = _probe(path)
        seen = bad = 0
        for frame in _frames(path, stream, fps=_sample_fps(stream, samples), count=samples):
            mask = gameplay.screen_region(frame)
            if mask is None:
                continue
            seen += 1
            if _too_oblique(gameplay._corners(mask), recording_aspect):
                bad += 1
        return bad / seen if seen else 0.0
    except Exception:  # noqa: BLE001 -- a detector must not break its caller
        return 0.0


def substitute_with_recording(
    clip_path: str | pathlib.Path,
    recording_path: str | pathlib.Path,
    out_path: str | pathlib.Path,
    *,
    window: tuple[float, float],
    ground: str = "#101014",
) -> pathlib.Path:
    """
    Replace a shot with the same number of seconds of the approved recording.

    Only seconds inside `window` are ever read (`trim` is the first thing that
    touches the recording). The start is chosen inside the window from the
    clip's name, the same deterministic rule as `place_gameplay_clip`, so two
    substituted shots of one cut do not replay the same second of the game.
    Framed at the clip's own size so the assembly step sees an ordinary shot.
    """
    import hashlib

    clip = pathlib.Path(clip_path)
    destination = pathlib.Path(out_path)
    stream = _probe(clip)
    seconds = max(0.5, stream.frames / max(stream.fps, 1.0))
    start, end = window
    latest = max(start, end - seconds)
    seed = int.from_bytes(hashlib.sha256(clip.name.encode()).digest()[:4], "big")
    offset = start + (seed % 1000) / 1000.0 * (latest - start)
    seconds = min(seconds, max(0.5, end - offset))
    trimmed = trim(
        pathlib.Path(recording_path),
        destination.with_name(destination.stem + "-trim.mp4"),
        start=offset,
        seconds=seconds,
    )
    return reframe(
        trimmed, destination, width=stream.width, height=stream.height, ground=ground
    )


@dataclass(frozen=True)
class ClipRepair:
    """What happened to one shot, for the event trail."""

    path: pathlib.Path
    action: str  # untouched | placed | substituted
    reason: str | None = None


def repair_clip(
    clip_path: str | pathlib.Path,
    recording_path: str | pathlib.Path,
    work_dir: str | pathlib.Path,
    *,
    window: tuple[float, float],
    prompt: str | None,
    require_orientation: str | None,
    fit: str,
    tag: str,
    device_check: "Callable[[pathlib.Path], bool] | None" = None,
    substitute_pool: "Sequence[tuple[pathlib.Path, tuple[float, float]]] | None" = None,
) -> ClipRepair:
    """
    Make one generated shot obey the phone-screen rule without re-rendering it.

      * no phone in the prompt and no key in the pixels -> untouched
      * keyed screen -> the recording is placed on it; if any sampled frame
        still shows an unfilled screen afterwards, or placement is impossible
        (too few keyed frames, phone held the wrong way) -> substituted
      * a phone in the prompt but no key in the pixels -> the model drew its
        own screen (or a blank one) -> substituted

    Never raises for a bad render: every path ends in a shot that shows either
    no phone or the operator's footage. It raises only if the recording itself
    cannot be read, which no re-render could fix either.
    """
    clip = pathlib.Path(clip_path)
    work = pathlib.Path(work_dir)
    keyed = clip_has_key_screen(clip)
    device = gameplay.prompt_shows_a_device(prompt) or gameplay.prompt_directs_the_key(prompt)

    def substitute(reason: str) -> ClipRepair:
        # FROM EVERY APPROVED SEGMENT, not just this item's one window
        # (2026-10-01): swaps cut from the same 20 seconds made whole videos
        # identical, and the duplicate gate refused them -- paid renders lost.
        # Chosen per shot from its own tag, so a cut's swaps differ.
        source, source_window = recording_path, window
        if substitute_pool:
            import hashlib

            seed = int.from_bytes(hashlib.sha256(tag.encode()).digest()[:4], "big")
            source, source_window = substitute_pool[seed % len(substitute_pool)]
        path = substitute_with_recording(
            clip, source, work / f"substitute-{tag}.mp4", window=source_window
        )
        return ClipRepair(path=path, action="substituted", reason=reason)

    if not keyed and not device:
        # Last look before calling it phone-free: a dim unfilled screen that
        # neither the prompt nor the placement mask noticed is still a purple
        # screen on a live account.
        if unfilled_frame_share(clip) > _MAX_UNFILLED_SHARE:
            return substitute("unfilled screen found in a shot the prompt did not describe")
        # AND LOOK (operator, 2026-09-29: "not some random video you generated").
        # A phone the prompt never named, whose screen the model filled with
        # plausible content, passes both checks above -- it is neither keyed
        # nor flat. Only a vision check sees it. `device_check` receives two
        # frames of the shot stacked in one image (one call, not two).
        if device_check is not None:
            from generation import qa_gates

            seconds = _probe(clip).frames / max(_probe(clip).fps, 1.0)
            strip = qa_gates.video_strip(clip, at_s=(seconds * 0.3, seconds * 0.75))
            if device_check(strip):
                return substitute("vision check found a device screen the prompt did not describe")
        return ClipRepair(path=clip, action="untouched")

    if not keyed:
        return substitute("the prompt puts a phone in shot but the render drew its own screen")

    # Frames whose purple screen placement will not find would ship purple.
    # Judged on the RAW clip -- see `unplaceable_key_share` for why never after.
    if unplaceable_key_share(clip) > _MAX_UNFILLED_SHARE:
        return substitute("some frames carry a purple screen placement cannot locate")

    # A screen seen nearly edge-on cannot show the game undistorted, however
    # correct the warp (item 201's last shot, 2026-09-29). A MAJORITY of
    # sampled frames, not any one: measured 2026-10-01 on item 267, a
    # handheld shot read as steep only in its first frames while the phone
    # moved into position, and "any frame" swapped the whole good shot.
    if oblique_screen_share(clip, pathlib.Path(recording_path)) > _MAX_OBLIQUE_SHARE:
        return substitute("the screen is seen too steeply to show the game undistorted")

    try:
        placed = place_gameplay_clip(
            clip,
            recording_path,
            work / f"gameplay-{tag}.mp4",
            require_orientation=require_orientation,
            fit=fit,
            window=window,
        )
    except NoScreenInClip:
        return substitute("too few frames carried a placeable screen")
    except gameplay.ScreenWrongOrientation:
        return substitute("the phone is held the wrong way for this game")
    return ClipRepair(path=placed, action="placed")
