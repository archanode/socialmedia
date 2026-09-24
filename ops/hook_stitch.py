"""
Put a generated hook in front of real footage so the join is invisible.

Operator, 2026-09-24: "the video hook is always before the video and it should
only be 2-3 seconds long and stiched seamlesly to the video!"

WHY NOT `ffmpeg -f concat`. The demuxer concat needs both inputs to agree on
codec, resolution, frame rate, pixel format, timebase AND audio layout, and
these two never do: the hook comes back from the vendor at whatever the model
renders, and the recordings are 384x848 at 60fps with an audio track. Feeding
mismatched inputs to the demuxer produces a file that plays -- and then stalls,
drops to one frame, or loses sound at the join, which is exactly the defect
that is invisible in a thumbnail and obvious in a feed.

So both halves are NORMALISED to one spec and re-encoded through the concat
filter, which resamples rather than assuming. That costs a pass over three
seconds of video and removes the whole class.

THE CANVAS IS THE RECORDING'S OWN SHAPE, NOT A BIGGER ONE. 384x848 is small,
and upscaling to 1080x1920 would make the PRODUCT footage soft to flatter the
hook -- backwards, since the product footage is the part that has to be
believed. The hook is scaled DOWN to meet it and letterboxed if its aspect
differs, so nothing real is ever resampled upward.

AUDIO. The recordings carry sound; a generated hook may not. A silent hook is
given real silence rather than no stream at all, because a cut whose first
clip has no audio track and whose second does is the other classic way the
join breaks -- players handle the transition inconsistently and some simply
stop the audio.
"""

from __future__ import annotations

import pathlib
import subprocess

from ops.install_ffmpeg import FFMPEG, FFPROBE

__all__ = ["StitchFailed", "probe", "stitch_hook_before"]

#: The recordings' native shape. Everything is normalised to this.
CANVAS_W, CANVAS_H = 384, 848
CANVAS_FPS = 30
AUDIO_RATE = 48000


class StitchFailed(RuntimeError):
    """The cut could not be built, or was built wrong."""


def probe(path: pathlib.Path | str) -> dict:
    """Duration, dimensions and whether there is an audio stream."""
    result = subprocess.run(
        [
            str(FFPROBE), "-v", "error", "-print_format", "json",
            "-show_streams", "-show_format", str(path),
        ],
        capture_output=True, text=True, timeout=120,
    )
    if result.returncode != 0:
        raise StitchFailed(f"ffprobe refused {pathlib.Path(path).name}: {result.stderr[:200]}")
    import json

    described = json.loads(result.stdout or "{}")
    video = [s for s in described.get("streams", []) if s.get("codec_type") == "video"]
    if not video:
        raise StitchFailed(f"{pathlib.Path(path).name} has no video stream")
    return {
        "duration": float(described.get("format", {}).get("duration", 0.0)),
        "width": int(video[0].get("width", 0)),
        "height": int(video[0].get("height", 0)),
        "has_audio": any(
            s.get("codec_type") == "audio" for s in described.get("streams", [])
        ),
    }


def stitch_hook_before(
    hook: pathlib.Path | str,
    body: pathlib.Path | str,
    out_path: pathlib.Path | str,
    *,
    body_from: float,
    body_to: float,
    hook_max_seconds: float = 3.0,
) -> pathlib.Path:
    """
    hook + body[body_from:body_to] -> out_path, one continuous cut.

    `body_from`/`body_to` are the REVIEWED window from the asset record and are
    not optional. The whole reason `gameplay.video` carries segments rather
    than filenames is that a recording's unreviewed seconds are exactly where
    the surfaces nobody approved live -- for ClickBid, an offer grid carrying a
    tile named "Mega Casino Fortune Slot" and a forex offer, both of which its
    own compliance record refuses.

    The hook is TRIMMED to `hook_max_seconds` rather than checked against it. A
    vendor that returns four seconds is not an error worth failing a batch
    over, and the operator's rule -- "only be 2-3 seconds long" -- is about
    what ships, not about what arrived.
    """
    hook, body, out_path = pathlib.Path(hook), pathlib.Path(body), pathlib.Path(out_path)
    if body_to <= body_from:
        raise StitchFailed(f"window {body_from}-{body_to} is empty or inverted")

    hook_info = probe(hook)
    body_info = probe(body)
    if body_info["duration"] + 0.5 < body_to:
        raise StitchFailed(
            f"{body.name} is {body_info['duration']:.1f}s but its approved "
            f"window ends at {body_to}s -- the record and the file disagree."
        )

    hook_seconds = min(hook_info["duration"], hook_max_seconds)
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # One filter graph, both halves normalised, then concat. `setsar=1` matters
    # more than it looks: a mismatched sample aspect ratio survives scaling and
    # shows up as a one-frame squeeze exactly at the join.
    # THE TWO HALVES ARE FITTED DIFFERENTLY, ON PURPOSE.
    #
    # The recordings are 384x848 -- TALLER than 9:16 -- and a vendor hook comes
    # back at 9:16. Fitting both by "decrease and pad" letterboxes the hook
    # with black bars that vanish at the cut, which is the opposite of
    # seamless: measured on the first stitch, the join was clean on duration
    # and obvious on screen.
    #
    # So the HOOK fills the canvas (increase, then centre-crop). It is
    # generated footage with no product in it, so losing its edges costs
    # nothing. The BODY is fitted (decrease, then pad) and never cropped: it is
    # real screen recording, and cropping it would cut into the interface the
    # post exists to show.
    hook_fit = (
        f"scale={CANVAS_W}:{CANVAS_H}:force_original_aspect_ratio=increase,"
        f"crop={CANVAS_W}:{CANVAS_H}"
    )
    body_fit = (
        f"scale={CANVAS_W}:{CANVAS_H}:force_original_aspect_ratio=decrease,"
        f"pad={CANVAS_W}:{CANVAS_H}:(ow-iw)/2:(oh-ih)/2:black"
    )
    common = f"setsar=1,fps={CANVAS_FPS},format=yuv420p"
    filtergraph = (
        f"[0:v]trim=0:{hook_seconds:.3f},setpts=PTS-STARTPTS,{hook_fit},{common}[hv];"
        f"[1:v]trim={body_from}:{body_to},setpts=PTS-STARTPTS,{body_fit},{common}[bv];"
        f"{_audio_chain(hook_info['has_audio'], body_info['has_audio'], hook_seconds, body_from, body_to)}"
        f"[hv][ha][bv][ba]concat=n=2:v=1:a=1[v][a]"
    )

    result = subprocess.run(
        [
            str(FFMPEG), "-v", "error", "-y",
            "-i", str(hook), "-i", str(body),
            "-filter_complex", filtergraph,
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "medium", "-crf", "20",
            "-c:a", "aac", "-b:a", "128k", "-ar", str(AUDIO_RATE),
            "-movflags", "+faststart",
            str(out_path),
        ],
        capture_output=True, text=True, timeout=600,
    )
    if result.returncode != 0:
        raise StitchFailed(f"ffmpeg failed: {result.stderr[-600:]}")

    # THE CUT IS MEASURED, NOT ASSUMED. A concat that silently dropped one
    # input still produces a playable file, and its only symptom is a duration
    # that is wrong by exactly the missing half.
    final = probe(out_path)
    expected = hook_seconds + (body_to - body_from)
    if abs(final["duration"] - expected) > 1.0:
        raise StitchFailed(
            f"the cut is {final['duration']:.1f}s but hook + window is "
            f"{expected:.1f}s. One half did not make it in."
        )
    if (final["width"], final["height"]) != (CANVAS_W, CANVAS_H):
        raise StitchFailed(
            f"the cut is {final['width']}x{final['height']}, not the "
            f"{CANVAS_W}x{CANVAS_H} canvas the recordings use."
        )
    return out_path


def _audio_chain(
    hook_audio: bool, body_audio: bool, hook_seconds: float, body_from: float, body_to: float
) -> str:
    """
    Both halves get a real audio stream, silent or not.

    A cut whose first clip has NO audio track and whose second does is the
    classic way a join breaks: the concat filter needs matching stream counts,
    and players that tolerate the mismatch often stop the sound entirely at the
    transition. `anullsrc` gives the hook genuine silence instead.
    """
    if hook_audio:
        head = (
            f"[0:a]atrim=0:{hook_seconds:.3f},asetpts=PTS-STARTPTS,"
            f"aformat=sample_rates={AUDIO_RATE}:channel_layouts=stereo[ha];"
        )
    else:
        head = (
            f"anullsrc=channel_layout=stereo:sample_rate={AUDIO_RATE}:"
            f"d={hook_seconds:.3f}[ha];"
        )
    if body_audio:
        tail = (
            f"[1:a]atrim={body_from}:{body_to},asetpts=PTS-STARTPTS,"
            f"aformat=sample_rates={AUDIO_RATE}:channel_layouts=stereo[ba];"
        )
    else:
        tail = (
            f"anullsrc=channel_layout=stereo:sample_rate={AUDIO_RATE}:"
            f"d={body_to - body_from:.3f}[ba];"
        )
    return head + tail
