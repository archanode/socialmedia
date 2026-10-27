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

THE CANVAS IS 1080x1920, AND THIS WAS WRONG ONCE. It was the recording's own
384x848, on the reasoning that upscaling the PRODUCT footage to flatter the
hook is backwards -- the product is the part that has to be believed. That
argument is still true about cropping and it was false about the frame, because
it left out the gate: REQ-018's spec table requires exactly 1080x1920 for video,
and `qa_gates` refused the first stitched cut that ever reached it with
"resolution 384x848 != 1080x1920". A cut at the recording's own size cannot be
published by this system at all, so "nothing real is resampled upward" was a
property of files that would never become posts.

The sixteen cuts approved on 2026-09-24 are all 384x848 for this reason. They
looked right -- at phone size they are -- and no gate had seen them, because the
batch script wrote them straight into `content_variants`.

So the body is scaled UP to fit 1080x1920 and PILLARBOXED on the brand's ink
ground (the recordings are 0.45:1, taller than 9:16). Upscaled, never cropped:
the treatment's rule is about the interface staying whole, and a 2.26x
resample keeps every pixel of it. The alternative -- crop to fill -- would take
20% off the top and bottom of the product screen, which is the thing the rule
actually forbids.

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
from ops.child_env import ffmpeg_env

__all__ = [
    "HOOK_MAX_SECONDS",
    "StitchFailed",
    "probe",
    "stitch_hook_before",
]

#: The operator's rule, as a number other modules can read: "it should
#: only be 2-3 seconds long". Named here rather than left as a default
#: argument because `pipeline` has to know how long a cut WILL be before it
#: builds one -- a duration floor checked against the wrong length is how a
#: 12-second cut got refused for being 9.
HOOK_MAX_SECONDS = 3.0

#: REQ-018's spec table, video half. Everything is normalised to this.
CANVAS_W, CANVAS_H = 1080, 1920

#: The pillarbox ground. `#14101F`, clickbid.io's own page background and the
#: same value `ops/still_compose.py` uses -- so the bars beside a recording are
#: the colour the site behind it would be, rather than black.
CANVAS_PAD = "0x14101F"
CANVAS_FPS = 30
AUDIO_RATE = 48000

#: Where the burned hook line sits, as a fraction of frame height. Same number
#: and same reasoning as `assembly.CAPTION_BAND_CENTER_RATIO`: the bottom band
#: belongs to the platform's own Reels/Stories UI, so a line anchored near the
#: bottom edge is a line the platform covers.
CAPTION_BAND_CENTER_RATIO = 0.62

#: Starting size for the burned hook line, shrunk by `_fit_font_size` until the
#: line fits the frame. Large on purpose: the Triple-Stack wants the promise
#: readable at a glance while the visual interrupt lands, so the fitter should
#: be reducing a bold line rather than growing a timid one.
#:
#: SCALED WITH THE CANVAS. This was 40 when the canvas was 384 wide. Left
#: alone through the move to 1080 it would have set the promise at a
#: thirty-seventh of the frame width -- legible in a file, invisible in a
#: feed -- so it keeps its RATIO to the frame rather than its value.
HOOK_FONT_SIZE = round(CANVAS_W * 40 / 384)

#: Side margin the burned line must leave clear, each side, in pixels.
HOOK_TEXT_MARGIN = round(CANVAS_W * 18 / 384)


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
        env=ffmpeg_env(),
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
    hook_max_seconds: float = HOOK_MAX_SECONDS,
    hook_text: str | None = None,
    font_path: pathlib.Path | str | None = None,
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
    # with bars that vanish at the cut, which is the opposite of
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
        f"pad={CANVAS_W}:{CANVAS_H}:(ow-iw)/2:(oh-ih)/2:{CANVAS_PAD}"
    )
    common = f"setsar=1,fps={CANVAS_FPS},format=yuv420p"

    # THE TEXT IS BURNED LOCALLY, NEVER RENDERED BY THE MODEL. The Triple-Stack
    # wants a 3-to-5 word promise on screen while the visual interrupt lands,
    # and the hook prompts explicitly forbid the model drawing ANY lettering --
    # `text_fidelity` exists in this codebase because generated type garbles a
    # meaningful fraction of the time, and a garbled brand promise is worse
    # than none.
    #
    # `textfile=` + `expansion=none` copied from `assembly.py`'s caption chain
    # and for its reasons: the text goes to a FILE so the filter graph never
    # carries operator copy, and expansion is off so a line containing
    # `%{...}` is drawn rather than evaluated.
    overlay = ""
    if hook_text:
        note = out_path.parent / f".hooktext-{out_path.stem}.txt"
        note.write_text(hook_text, encoding="utf-8")
        # THE BRAND FACE, NOT FFMPEG'S DEFAULT. Without `fontfile` drawtext
        # falls back to a serif, which on the first cut put a typewriter
        # caption over a product whose own site is set in a heavy geometric
        # sans. The kit is `config/assets/brand/<slug>/fonts/headline.ttf`
        # (Bricolage Grotesque for ClickBid, SIL OFL), and it is the same file
        # `compositing.py` sets stills in -- so a hook line and a still
        # headline are the same typeface rather than two houses.
        font_opt = ""
        font_size = HOOK_FONT_SIZE
        if font_path is not None and pathlib.Path(font_path).is_file():
            escaped = pathlib.Path(font_path).as_posix().replace(":", r"\:")
            font_opt = f":fontfile='{escaped}'"
            # THE LINE IS FITTED TO THE FRAME, NOT ASSUMED TO FIT.
            #
            # drawtext centres with `x=(w-text_w)/2`, which centres an
            # OVERFLOW just as happily as a fit: measured on the first batch,
            # three of four archetypes rendered clipped at both edges --
            # "Small amounts. Real ones." came out as "...all amounts. Real
            # on...". The canvas is only 384px wide, so a 25-character line at
            # 38px never had room.
            #
            # Measured with the real font rather than estimated from character
            # count, because a proportional face makes that estimate wrong in
            # whichever direction the copy happens to fall.
            font_size = _fit_font_size(hook_text, font_path)
        overlay = (
            # The drive letter's colon is an option separator inside a drawtext
            # filter, so it is escaped rather than quoted around.
            ",drawtext=textfile='" + note.as_posix().replace(":", r"\:") + "'"
            + font_opt +
            ":expansion=none:fontcolor=white:fontsize=" + str(font_size) + ":borderw=3"
            ":bordercolor=black@0.9:x=(w-text_w)/2"
            f":y=h*{CAPTION_BAND_CENTER_RATIO}-text_h/2"
        )

    filtergraph = (
        f"[0:v]trim=0:{hook_seconds:.3f},setpts=PTS-STARTPTS,{hook_fit},{common}{overlay}[hv];"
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
        env=ffmpeg_env(),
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
            f"{CANVAS_W}x{CANVAS_H} canvas REQ-018's spec table requires."
        )
    return out_path


def _fit_font_size(text: str, font_path: pathlib.Path | str) -> int:
    """
    The largest size at which `text` fits the canvas width, with margins.

    Measured with the REAL font through Pillow. Estimating from character
    count is wrong for a proportional face in whichever direction the copy
    falls, and the failure is silent -- drawtext renders the overflow centred
    and clipped rather than complaining.
    """
    from PIL import ImageFont

    usable = CANVAS_W - HOOK_TEXT_MARGIN * 2
    for size in range(HOOK_FONT_SIZE, 13, -1):
        try:
            font = ImageFont.truetype(str(font_path), size)
        except OSError:
            return HOOK_FONT_SIZE
        left, _, right, _ = font.getbbox(text)
        if right - left <= usable:
            return size
    return 14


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
