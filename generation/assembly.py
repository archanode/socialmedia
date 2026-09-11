r"""
Shot assembly: clips -> a 15-30s publishable cut, hook first, captions burned in.

Why assembly exists at all
----------------------------
A single generated clip tops out around 5-10 seconds. Engagement peaks at 15-30s
`[E]`, so a publishable video REQUIRES a seam that joins several clips. That is
the whole reason for this module: the ceiling on one generation is not the
ceiling on one post.

The division of labour, from 03-RESEARCH's responsibility map
---------------------------------------------------------------
**ffmpeg does the pixels; this module decides the edit.** Which clips, in what
order, where the hook goes, when each caption is on screen, where the cover
frame is cut. None of that is ffmpeg's judgment and none of it is a model's --
it is an `AssemblyPlan`, which is data, inspectable and testable without
touching a frame.

Hook-first is structural, not hoped for
-----------------------------------------
`AssemblyPlan.ordered_clips()` moves the hook clip to index 0. The plan does not
carry a "please put the hook first" instruction that a caller might forget; the
ordering IS the plan's output, so criterion 5's "hook in the first 1-3 seconds"
is a property of construction and the test asserts a property rather than a
convention.

Audio is generated or silent, and there is no third branch (REQ-026)
----------------------------------------------------------------------
`AssemblyPlan.audio_source` is either the `SILENT` sentinel or a
`generation_job:<id>` reference. An arbitrary path cannot be handed to this
module: `_require_controlled_audio` refuses it at construction. That is the
structural half of REQ-026 -- TikTok's Commercial Music Library is cleared for
TikTok only and the clearance dies the moment a creative is cross-posted, and
this architecture cross-posts every creative. Silence with burned captions is a
legitimate publishable variant, not a degraded one.

Nothing we did not generate enters the filtergraph (T-03-18)
--------------------------------------------------------------
The threat model asks for "a single quoting helper with its own test battery".
Two were written and ffmpeg rejected both -- see `_graph_name` for the exact
failures. A filtergraph is unescaped at two levels, so a string escaped
correctly for one is wrong at the other, and the layer count is invisible from
the call site.

So the surface is removed rather than escaped, twice over:

  * caption TEXT goes to UTF-8 files referenced with `textfile=`, plus
    `expansion=none` so ffmpeg does not evaluate `%{...}` in copy it did not
    write;
  * every NAME in the graph is a bare basename this module generated
    (`caption-0.txt`, `font.ttf`), with ffmpeg run using `cwd=work`. A brand kit
    font is copied in rather than referenced where it lives.

Hostile paths still reach ffmpeg -- as `cwd` and in argv -- and neither is
parsed by the filter grammar. `tests/test_assembly.py` assembles a real cut from
a directory named `O'Brien's clips` to prove it, because the only authority on
what ffmpeg accepts is ffmpeg.

Every subprocess call
-----------------------
Absolute path from `ops.install_ffmpeg`, `shell=False`, an explicit timeout
(T-03-20: a corrupt clip must not hang the stage forever), and stderr scrubbed
of the working directory before it can reach an exception message.
"""

from __future__ import annotations

import dataclasses
import json
import os
import pathlib
import re
import shutil
import subprocess
import tempfile
from typing import Any, Iterable, Sequence

from ops.child_env import FFMPEG_ALLOWED_ENV, ffmpeg_env
from ops.install_ffmpeg import FFMPEG, FFPROBE, FfmpegUnavailable, require_toolchain

# ---------------------------------------------------------------------------
# The publishable target. One table, restated nowhere else in this module.
# ---------------------------------------------------------------------------

#: 9:16 vertical at 1080x1920 -- REQ-018's hard-coded spec table, video half.
TARGET_WIDTH = 1080
TARGET_HEIGHT = 1920
TARGET_FPS = 30

#: Engagement peaks at 15-30s `[E]`. A cut outside this window is refused rather
#: than emitted, because "slightly too short" is exactly the kind of defect that
#: gets shipped once and then normalized.
MIN_DURATION_S = 15.0
MAX_DURATION_S = 30.0

#: Duration tolerance, seconds. Container duration and the sum of clip durations
#: disagree by a frame or two after a concat; that is re-muxing, not a plan error.
DURATION_TOLERANCE_S = 0.75

#: The REQ-026 sentinel. An explicit value, never `None` -- `None` reads as "not
#: set yet" and would let a forgotten field silently mean "no audio, fine".
SILENT = "silent"

#: The only other accepted shape: a row in `generation_jobs`.
GENERATION_JOB_PREFIX = "generation_job:"

_FFMPEG_TIMEOUT_S = 600
_FFPROBE_TIMEOUT_S = 60

#: Where a burned caption's block is CENTRED vertically, as a fraction of the
#: frame height. One constant, because the number was previously an expression
#: buried in the drawtext options and its wrongness was invisible until a
#: phone showed it.
#:
#: The old position was `y = h - text_h - 220`: the caption's BOTTOM sat 220px
#: off the bottom of a 1920px frame, i.e. the text lived around 88% of the way
#: down -- inside the band where Reels and Stories draw their own UI (caption,
#: audio attribution, action rail). `compositing.py` models the same fact for
#: stills: its `story` layout insets top AND bottom because "Stories and Reels
#: put UI over both bands", and the platform chrome at the bottom is the
#: deeper of the two. A caption burned there is a caption the platform covers.
#:
#: 0.62 puts the block in the LOWER-MIDDLE THIRD: below the subject (these are
#: card-table compositions whose action is centre-frame), comfortably above
#: the bottom UI band, and consistent with where platform-native captions sit.
#: An ENGINEERING DEFAULT, not an evidence-derived figure -- there is no
#: measured safe-area contract in this project's evidence base, and the
#: platforms publish none; when a real device screenshot shows chrome over a
#: burned line, THAT observation is what should move this number.
CAPTION_BAND_CENTER_RATIO = 0.62


class AssemblyError(RuntimeError):
    """Assembly could not produce a publishable cut. Always says which rule."""


class AssemblyTooShort(AssemblyError):
    """
    The plan's clips cannot reach `MIN_DURATION_S`.

    Its own type because the remedy is upstream: generate another clip or
    lengthen one. Emitting a 9-second cut and letting the spec gate reject it
    later would spend the encode and lose the reason.
    """


class AudioRightsRefused(AssemblyError):
    """
    REQ-026. The plan named an audio source that is neither generated nor silent.

    Never caught-and-continued anywhere in this package. A cut whose audio
    rights we cannot defend is not a cut with a warning attached; it is one that
    must not exist, because the exposure lands after publication and after
    cross-posting, when it is no longer removable.
    """


# ---------------------------------------------------------------------------
# The plan
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class CaptionLine:
    """One burned caption and the window it is on screen."""

    text: str
    start_s: float
    end_s: float

    def __post_init__(self) -> None:
        if self.end_s <= self.start_s:
            raise ValueError(
                f"caption {self.text!r} ends at {self.end_s} which is not after "
                f"{self.start_s}"
            )


@dataclasses.dataclass(frozen=True)
class AssemblyPlan:
    """
    The edit, as data. Everything ffmpeg is told to do is derived from this.

    Args:
        clips: source clip paths, in narrative order BEFORE the hook is hoisted.
        hook_index: which of them opens the cut. Validated against `clips`.
        audio_source: `SILENT` or `generation_job:<id>` (REQ-026). No third form.
        audio_path: the rendered voiceover, required when `audio_source` names a
            job and forbidden when it is `SILENT` -- the sentinel and a file
            disagreeing is a state nobody should have to reconcile at mux time.
        captions: burned caption lines with their windows.
        cover_ts: where the cover frame is cut, seconds into the FINAL cut.
        font_path: brand kit font; Pillow-style fallback to ffmpeg's default
            when absent.
    """

    clips: tuple[pathlib.Path, ...]
    hook_index: int = 0
    audio_source: str = SILENT
    audio_path: pathlib.Path | None = None
    captions: tuple[CaptionLine, ...] = ()
    cover_ts: float = 1.0
    font_path: pathlib.Path | None = None
    min_duration_s: float = MIN_DURATION_S
    max_duration_s: float = MAX_DURATION_S

    def __post_init__(self) -> None:
        if not self.clips:
            raise ValueError("an AssemblyPlan with no clips is not an edit")
        if not 0 <= self.hook_index < len(self.clips):
            raise ValueError(
                f"hook_index {self.hook_index} is outside clips[0:{len(self.clips)}]"
            )
        _require_controlled_audio(self.audio_source, self.audio_path)

    def ordered_clips(self) -> tuple[pathlib.Path, ...]:
        """
        The hook first, then everything else in its original order.

        This is where criterion 5's "hook in the first 1-3 seconds" is enforced.
        Not a comment asking the caller to sort, and not a flag `assemble` reads
        -- the ORDER the encoder receives is computed here, so there is no path
        through this module that puts the hook anywhere else.
        """
        hook = self.clips[self.hook_index]
        rest = tuple(c for i, c in enumerate(self.clips) if i != self.hook_index)
        return (hook, *rest)


def _require_controlled_audio(
    audio_source: str, audio_path: pathlib.Path | None
) -> None:
    """
    REQ-026's structural half. Two shapes are legal; everything else raises.

    Deliberately a REFUSAL at construction rather than a check at mux time. By
    mux time the clips have been generated and the credits are spent, and a
    control that fires after the money is a report rather than a gate.
    """
    if audio_source == SILENT:
        if audio_path is not None:
            raise AudioRightsRefused(
                f"audio_source is {SILENT!r} but audio_path is {audio_path}. A "
                f"sentinel saying 'no audio' next to a file that is audio is a "
                f"state nobody can resolve correctly at mux time -- pick one."
            )
        return
    if audio_source.startswith(GENERATION_JOB_PREFIX):
        job_ref = audio_source[len(GENERATION_JOB_PREFIX) :]
        if not job_ref.strip():
            raise AudioRightsRefused(
                f"audio_source {audio_source!r} names no generation_jobs row. "
                f"The rights trace IS the row id; a prefix with nothing after "
                f"it traces to nothing."
            )
        if audio_path is None:
            raise AudioRightsRefused(
                f"audio_source {audio_source!r} names a generated track but no "
                f"audio_path was given. There is nothing to mux."
            )
        return
    raise AudioRightsRefused(
        f"audio_source {audio_source!r} is neither {SILENT!r} nor "
        f"{GENERATION_JOB_PREFIX}<id>. REQ-026: audio is generated or silent, "
        f"and there is no third path. Platform music libraries are structurally "
        f"unusable here -- TikTok's Commercial Music Library is cleared for "
        f"TikTok ONLY and the clearance is lost the moment a creative is "
        f"cross-posted, which this architecture does to every creative."
    )


@dataclasses.dataclass(frozen=True)
class AssemblyResult:
    """What assembly produced, and what it measured about it."""

    video: pathlib.Path
    cover: pathlib.Path
    duration_s: float
    clip_order: tuple[pathlib.Path, ...]
    hook: pathlib.Path
    audio_source: str


# ---------------------------------------------------------------------------
# Escaping -- for paths only, because text never gets here
# ---------------------------------------------------------------------------


#: The only characters allowed in a name this module puts into a filtergraph.
#:
#: Not an escape list -- an ALPHABET. Every name in the graph is generated by
#: this module (`caption-0.txt`, `font.ttf`), so the property to enforce is that
#: they stay boring, which is checkable in one line and cannot be got subtly
#: wrong the way escaping can.
_GRAPH_SAFE = re.compile(r"\A[A-Za-z0-9._-]+\Z")


class FiltergraphUnsafe(AssemblyError):
    """A name headed for a filtergraph left the safe alphabet. Never escaped around."""


def _graph_name(name: str) -> str:
    r"""
    Assert a basename is filtergraph-safe and return it. T-03-18's real answer.

    **Why an alphabet instead of an escaping helper.** The threat model asked
    for "a single quoting helper with its own test battery". Two were written
    and both were wrong, each in a way that only ffmpeg could reveal:

      1. `\'` and `\:` for the UNQUOTED context, used inside quotes ->
         `No such filter: '0.500'` on a directory named `O'Brien's clips`.
      2. The documented quoted-context idiom, `'` -> `'\''` -> ffmpeg silently
         DROPPED the apostrophes and then could not open
         `.../OBriens clips/work/caption-0.txt`.

    The second failure is the instructive one. A filtergraph is unescaped at two
    levels -- once splitting the chain, once parsing each filter's options -- so
    a correctly-escaped-for-one-level string is wrong at the other, and the
    number of layers is not visible from the call site. An escaping helper for
    this grammar is a thing you can only ever be provisionally right about.

    So the surface is removed instead. `_mux_and_caption` runs ffmpeg with
    `cwd` set to the work directory and the graph references BARE BASENAMES that
    this module generated: no drive letter, no separators, no quotes, no spaces.
    The hostile directory name still exists and is still passed to ffmpeg -- as
    `cwd` and in argv, neither of which is parsed by the filter grammar.

    Combined with `textfile=`, nothing a copywriter, a model, an operator or a
    filesystem chose ever reaches a filtergraph. That is a property, not a
    promise about a regex.
    """
    if not _GRAPH_SAFE.match(name):
        raise FiltergraphUnsafe(
            f"{name!r} is not a filtergraph-safe basename. Names reaching a "
            f"filtergraph are generated by this module and must stay within "
            f"[A-Za-z0-9._-]; escaping around this instead is how both earlier "
            f"attempts failed."
        )
    return name


# ---------------------------------------------------------------------------
# Subprocess plumbing
# ---------------------------------------------------------------------------


def _scrub(text: str) -> str:
    """
    ffmpeg's stderr is verbose and echoes every input path. Keep the tail.

    The tail is where the error is; the head is the build banner and the
    configuration line, which is 2KB of noise in every exception message.
    """
    lines = [line for line in (text or "").splitlines() if line.strip()]
    return "\n".join(lines[-12:])


#: Everything ffmpeg/ffprobe is allowed to see. WR-06, and the same argument as
#: `higgsfield_cli._HF_ALLOWED_ENV`: an allowlist fails towards isolation, a
#: denylist fails towards leakage.
#:
#: `_run` passed no `env=` at all, which means ffmpeg got `os.environ` whole --
#: and the process it inherits from is the orchestrator, the one running the
#: Agent SDK. Shorter than the CLI's list because ffmpeg needs less: no
#: `USERPROFILE` (it has no per-user state), and `TEMP`/`TMP` only because a
#: filter graph can spill.
#:
#: LIFTED to `ops/child_env.py` (T-03-25) and re-exported here. `ops` launches
#: ffmpeg too -- `install_ffmpeg._probe_version` runs `-version` on both
#: binaries, and `assemble` reaches it through `require_toolchain()` before
#: every render -- and `ops` importing this module would invert the dependency,
#: since the FFMPEG/FFPROBE constants above come the other way. Two allowlists
#: for one binary is one allowlist that gets fixed and one that does not.
#:
#: The names stay bound here because the tripwire and the WR-06 test both name
#: `assembly.ffmpeg_env` by hand, and because this is where a reader looking for
#: "what does the encode see" will look first.
_FFMPEG_ALLOWED_ENV = FFMPEG_ALLOWED_ENV


def _run(
    args: Sequence[str],
    *,
    timeout: int,
    what: str,
    cwd: pathlib.Path | None = None,
) -> subprocess.CompletedProcess:
    """
    One ffmpeg/ffprobe invocation: absolute path, no shell, explicit timeout,
    constructed environment.

    The timeout is T-03-20's mitigation and it is on EVERY call, not only the
    encode: a corrupt clip can hang a probe just as easily, and a stage blocked
    forever on a subprocess is a pipeline that never reports anything at all.

    `env=` is likewise on every call. Omitting it hands the child `os.environ`,
    and the parent here is the orchestrator process that runs the Agent SDK
    (WR-06).
    """
    try:
        result = subprocess.run(  # noqa: S603 - absolute path, fixed argv, shell=False
            list(args),
            capture_output=True,
            text=True,
            timeout=timeout,
            shell=False,
            env=ffmpeg_env(),
            cwd=str(cwd) if cwd is not None else None,
        )
    except FileNotFoundError as exc:
        raise FfmpegUnavailable(
            f"{args[0]} is not on this machine. Install once with "
            f"`.venv\\Scripts\\python.exe -m ops.install_ffmpeg`."
        ) from exc
    except subprocess.TimeoutExpired as exc:
        raise AssemblyError(
            f"{what} exceeded {timeout}s and was killed. A clip that cannot be "
            f"read in that time is treated as corrupt rather than waited on "
            f"(T-03-20)."
        ) from exc
    if result.returncode != 0:
        raise AssemblyError(f"{what} failed (exit {result.returncode}):\n{_scrub(result.stderr)}")
    return result


def probe(path: pathlib.Path | str) -> dict[str, Any]:
    """
    `ffprobe -show_format -show_streams`, as a dict. The shape RESEARCH specifies.

    Shared by assembly and by REQ-018's spec gate so the two cannot disagree
    about what the file is -- one prober, one answer.
    """
    result = _run(
        [
            str(FFPROBE),
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(path),
        ],
        timeout=_FFPROBE_TIMEOUT_S,
        what=f"ffprobe {pathlib.Path(path).name}",
    )
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise AssemblyError(
            f"ffprobe returned unparseable JSON for {pathlib.Path(path).name}"
        ) from exc


def duration_of(path: pathlib.Path | str) -> float:
    """Container duration in seconds."""
    data = probe(path)
    raw = data.get("format", {}).get("duration")
    if raw is None:
        raise AssemblyError(f"{pathlib.Path(path).name} reports no container duration")
    return float(raw)


# ---------------------------------------------------------------------------
# The steps
# ---------------------------------------------------------------------------


def _normalize(clip: pathlib.Path, dest: pathlib.Path) -> pathlib.Path:
    """
    One clip -> 1080x1920 H.264, 30fps, with a stereo AAC track.

    `scale` then `pad` rather than a crop: a crop silently removes whatever the
    generator put at the edges, and the thing most often at the edge of a
    generated clip is the subject. Padding is visible and honest.

    An AAC track is added unconditionally -- `anullsrc` when the source is
    silent. Concat's demuxer requires every input to have the same stream
    layout, and a clip with no audio stream next to one with audio produces a
    cut whose audio stops partway through with no error anywhere.
    """
    vf = (
        f"scale={TARGET_WIDTH}:{TARGET_HEIGHT}:force_original_aspect_ratio=decrease,"
        f"pad={TARGET_WIDTH}:{TARGET_HEIGHT}:(ow-iw)/2:(oh-ih)/2:color=black,"
        f"setsar=1,fps={TARGET_FPS}"
    )
    args = [
        str(FFMPEG),
        "-y",
        "-i",
        str(clip),
        "-f",
        "lavfi",
        "-i",
        "anullsrc=channel_layout=stereo:sample_rate=48000",
        "-map",
        "0:v:0",
        # The source's own audio when it has one, silence when it does not.
        # `-map 0:a:0?` is the optional-stream form; without the `?` a silent
        # source clip fails the whole encode.
        "-map",
        "0:a:0?",
        "-shortest",
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-ar",
        "48000",
        "-ac",
        "2",
        str(dest),
    ]
    _run(args, timeout=_FFMPEG_TIMEOUT_S, what=f"normalizing {clip.name}")
    if not _has_audio(dest):
        # The source had no audio track, so `-map 0:a:0?` mapped nothing and
        # the anullsrc input went unused. Re-encode with silence mapped in.
        args[args.index("-map", args.index("-map") + 1) + 1] = "1:a:0"
        _run(args, timeout=_FFMPEG_TIMEOUT_S, what=f"normalizing (silent) {clip.name}")
    return dest


def _has_audio(path: pathlib.Path) -> bool:
    return any(s.get("codec_type") == "audio" for s in probe(path).get("streams", []))


def _concat(clips: Sequence[pathlib.Path], dest: pathlib.Path, work: pathlib.Path) -> pathlib.Path:
    """
    Join normalized clips with the concat DEMUXER.

    The demuxer rather than the concat filter: the inputs are already identical
    in codec, resolution and rate after `_normalize`, so this is a stream copy
    -- no re-encode, no generation loss, and no filter graph that scales with
    clip count.

    The list file's paths are single-quoted with `'` doubled, which is the
    demuxer's own escaping rule and NOT the filtergraph rule two functions up.
    Two different escaping regimes in one module is a real trap, so they are
    kept in separate functions and neither reaches for the other's helper.
    """
    listing = work / "concat.txt"
    lines = []
    for clip in clips:
        as_posix = str(clip).replace("\\", "/").replace("'", "'\\''")
        lines.append(f"file '{as_posix}'")
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")

    _run(
        [
            str(FFMPEG),
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(listing),
            "-c",
            "copy",
            str(dest),
        ],
        timeout=_FFMPEG_TIMEOUT_S,
        what="concatenating clips",
    )
    return dest


def _caption_filters(
    captions: Iterable[CaptionLine],
    work: pathlib.Path,
    font_path: pathlib.Path | None,
) -> str:
    """
    Build the drawtext chain. Caption TEXT goes to files, never into the graph.

    `expansion=none` matters as much as `textfile=`: with expansion on, ffmpeg
    interprets `%{...}` sequences inside the caption, so a copywriter who writes
    `100%{off}` gets an ffmpeg error at best and an unintended substitution at
    worst. We did not write that text and we should not be evaluating it.
    """
    graph_font: str | None = None
    if font_path is not None:
        # COPIED into the work dir under a boring name rather than referenced
        # where it lives. A brand kit font can sit anywhere -- including a path
        # with an apostrophe -- and this is the same move as `textfile=`: the
        # graph only ever names something this module created.
        graph_font = _graph_name("font" + pathlib.Path(font_path).suffix.lower())
        shutil.copyfile(font_path, work / graph_font)

    filters: list[str] = []
    for index, caption in enumerate(captions):
        name = _graph_name(f"caption-{index}.txt")
        (work / name).write_text(caption.text, encoding="utf-8")
        options = [
            f"textfile={name}",
            "expansion=none",
            "fontcolor=white",
            "fontsize=56",
            "borderw=4",
            "bordercolor=black@0.9",
            "x=(w-text_w)/2",
            # Centred in the lower-middle third, NOT anchored to the bottom
            # edge -- the bottom band belongs to the platform's own UI. See
            # `CAPTION_BAND_CENTER_RATIO` for the measurement and the model.
            f"y=h*{CAPTION_BAND_CENTER_RATIO}-text_h/2",
            f"enable='between(t,{caption.start_s:.3f},{caption.end_s:.3f})'",
        ]
        if graph_font is not None:
            options.insert(1, f"fontfile={graph_font}")
        filters.append("drawtext=" + ":".join(options))
    return ",".join(filters)


def even_caption_windows(
    lines: Sequence[str], total_duration_s: float
) -> tuple[CaptionLine, ...]:
    """
    Split `total_duration_s` evenly across `lines`. The silent-cut fallback.

    Honest about what it is: an even split is not a transcript-derived timing
    and it will drift from spoken words. It is correct for a silent cut, where
    there are no spoken words to drift from, and it is the fallback -- not the
    default -- when a voiceover exists.
    """
    if not lines:
        return ()
    span = total_duration_s / len(lines)
    return tuple(
        CaptionLine(text=text, start_s=i * span, end_s=(i + 1) * span)
        for i, text in enumerate(lines)
    )


# ---------------------------------------------------------------------------
# Transcript-derived caption timing (faster-whisper)
# ---------------------------------------------------------------------------

#: How far ahead of the cursor a line's opening word may be found.
#:
#: Bounded so that a mis-transcribed word cannot cause a line to match something
#: much later in the audio -- a caption that appears twenty words after it was
#: spoken is worse than one on an even split, because it looks deliberate.
_ALIGN_LOOKAHEAD_WORDS = 12


@dataclasses.dataclass(frozen=True)
class TranscribedWord:
    """One word and when it was spoken. The only shape alignment needs."""

    text: str
    start_s: float
    end_s: float


def _normalize_word(text: str) -> str:
    return "".join(c for c in text.lower() if c.isalnum())


# ---------------------------------------------------------------------------
# There is NO default transcriber, and that is a measurement, not an omission
# ---------------------------------------------------------------------------
#
# The plan specified faster-whisper 1.2.1 for this, it was approved at 03-01's
# legitimacy checkpoint, and it was installed here. It installs clean on this
# machine's Python 3.14.3 -- cp314 wheels throughout, no source build -- and
# then:
#
#     WhisperModel("tiny", device="cpu", compute_type="int8")
#     -> Windows fatal exception: access violation      (exit 139)
#
# MEASURED 2026-09-03, reproducibly, both under pytest and in a bare script,
# with ctranslate2 4.8.2. The model downloads fine; the crash is in native model
# loading, and it took the whole interpreter with it.
#
# That is why there is no `transcriber=None -> import faster_whisper` default
# here, and the reason is specific rather than squeamish. **A segfault is not an
# exception.** The `try/except` below cannot catch it, `finally` does not run,
# and the process is gone -- so a fallback advertised as "any transcription
# failure lands on the even split" would be FALSE for the one failure this
# machine actually produces. A guarantee that holds for the failures you
# imagined and not the one you measured is worse than no guarantee, because it
# gets relied on. In an unattended scheduler this is a 3am process death with no
# Python traceback anywhere.
#
# The alignment logic below is kept, tested and mutation-verified, because it is
# correct and the seam costs nothing. What is NOT shipped is a default that can
# hard-kill the service. A working transcriber -- a fixed ctranslate2, a
# different backend, or whisper behind a subprocess boundary where a crashed
# child is an exit code the parent can read -- plugs straight in.
#
# This is the same shape as CLAUDE.md's SPIKE-003 note on `nodriver`: a package
# that installs and does not run. Recorded the same way, so the next plan does
# not rediscover it.


def caption_windows_from_audio(
    audio_path: pathlib.Path | str,
    lines: Sequence[str],
    *,
    total_duration_s: float,
    transcriber: Any = None,
) -> tuple[CaptionLine, ...]:
    """
    Align known caption lines to when they were actually spoken.

    With no `transcriber` this returns `even_caption_windows` immediately -- see
    the block above for why there is no default one. Supply a callable taking a
    path and returning `TranscribedWord`s to get real alignment.

    Falls back to `even_caption_windows` -- whole, never partly -- if the
    transcript cannot be produced or any line cannot be located in it.

    **All or nothing, on purpose.** Mixing aligned lines with evenly-spaced ones
    produces captions that are right for a while and then quietly wrong, which
    is harder to notice and harder to diagnose than captions that are uniformly
    approximate. A partial alignment also tends to overlap, and two captions on
    screen at once is a defect a viewer sees immediately and a test does not.
    """
    if not lines:
        return ()

    if transcriber is None:
        return even_caption_windows(lines, total_duration_s)

    try:
        words = list(transcriber(audio_path))
    except Exception:  # noqa: BLE001 - any transcription failure is the same answer
        return even_caption_windows(lines, total_duration_s)

    if not words:
        return even_caption_windows(lines, total_duration_s)

    aligned: list[CaptionLine] = []
    cursor = 0
    for line in lines:
        tokens = [t for t in (_normalize_word(w) for w in line.split()) if t]
        if not tokens:
            return even_caption_windows(lines, total_duration_s)

        start_index = None
        limit = min(len(words), cursor + _ALIGN_LOOKAHEAD_WORDS)
        for index in range(cursor, limit):
            if _normalize_word(words[index].text) == tokens[0]:
                start_index = index
                break
        if start_index is None:
            return even_caption_windows(lines, total_duration_s)

        end_index = min(start_index + len(tokens) - 1, len(words) - 1)
        aligned.append(
            CaptionLine(
                text=line,
                start_s=words[start_index].start_s,
                # The word's end, not the next word's start: a caption that
                # lingers into the following line's first syllable reads as a
                # bug even though the numbers look fine.
                end_s=max(words[end_index].end_s, words[start_index].start_s + 0.2),
            )
        )
        cursor = end_index + 1

    return tuple(aligned)


def _mux_and_caption(
    source: pathlib.Path,
    dest: pathlib.Path,
    *,
    plan: AssemblyPlan,
    work: pathlib.Path,
) -> pathlib.Path:
    """
    Burn captions and lay the controlled-rights audio track over the cut.

    One encode, not two. Burning captions and then muxing audio in a second pass
    would re-encode the video a second time for no reason, and every extra
    generation is quality thrown away for nothing.
    """
    args: list[str] = [str(FFMPEG), "-y", "-i", str(source)]

    if plan.audio_source == SILENT:
        args += ["-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000"]
    else:
        args += ["-i", str(plan.audio_path)]

    filters = _caption_filters(plan.captions, work, plan.font_path)
    if filters:
        args += ["-vf", filters]

    args += [
        "-map",
        "0:v:0",
        "-map",
        "1:a:0",
        "-shortest",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-profile:v",
        "high",
        "-c:a",
        "aac",
        "-b:a",
        "128k",
        "-ar",
        "48000",
        "-ac",
        "2",
        # `+faststart` moves the moov atom to the front. Platforms and CDNs
        # fetch progressively, and a moov atom at the end makes the first frame
        # wait for the whole file.
        "-movflags",
        "+faststart",
        str(dest),
    ]
    # `cwd=work` is load-bearing, not tidiness: it is what lets the filtergraph
    # reference bare basenames instead of paths that would need escaping in a
    # grammar with two unescaping levels. See `_graph_name`.
    _run(
        args,
        timeout=_FFMPEG_TIMEOUT_S,
        what="burning captions and muxing audio",
        cwd=work,
    )
    return dest


def extract_cover(video: pathlib.Path, dest: pathlib.Path, *, at_s: float) -> pathlib.Path:
    """
    Cut one frame as a JPEG at the plan's timestamp, at the target resolution.

    `-ss` BEFORE `-i` so ffmpeg seeks rather than decoding up to the timestamp.
    On a 30 second cut the difference is small; on the input seek being wrong it
    is the difference between a cover frame and the first frame.
    """
    _run(
        [
            str(FFMPEG),
            "-y",
            "-ss",
            f"{at_s:.3f}",
            "-i",
            str(video),
            "-frames:v",
            "1",
            "-vf",
            f"scale={TARGET_WIDTH}:{TARGET_HEIGHT}",
            "-q:v",
            "3",
            str(dest),
        ],
        timeout=_FFPROBE_TIMEOUT_S,
        what="extracting the cover frame",
    )
    if not dest.is_file() or dest.stat().st_size == 0:
        raise AssemblyError(
            f"cover extraction at t={at_s}s produced no bytes. A timestamp past "
            f"the end of the cut yields an empty file and exit 0, which is the "
            f"one ffmpeg failure that does not look like one."
        )
    return dest


# ---------------------------------------------------------------------------
# The whole edit
# ---------------------------------------------------------------------------


def assemble(
    plan: AssemblyPlan,
    out_path: pathlib.Path | str,
    *,
    cover_path: pathlib.Path | str | None = None,
    work_dir: pathlib.Path | str | None = None,
) -> AssemblyResult:
    """
    Turn an `AssemblyPlan` into a publishable cut plus its cover frame.

    normalize -> concat -> burn captions + lay audio -> measure -> cover.

    **This is not the last write.** `generation/pipeline.py` embeds the C2PA
    manifest on the bytes this returns, and nothing may touch the file after
    that -- measured on this machine 2026-09-03: sign an mp4, re-encode it with
    ffmpeg, read it back, and c2pa reports `ManifestNotFound: no JUMBF data
    found`. The manifest does not degrade and does not warn. It is gone.

    Raises:
        AssemblyTooShort: the clips cannot reach the plan's floor.
        AssemblyError: any ffmpeg failure, or a cut outside the duration window.
        AudioRightsRefused: raised by `AssemblyPlan` construction (REQ-026).
        FfmpegUnavailable: the toolchain is missing.
    """
    require_toolchain()

    destination = pathlib.Path(out_path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    work = pathlib.Path(work_dir or tempfile.mkdtemp(prefix="assembly-"))
    work.mkdir(parents=True, exist_ok=True)

    ordered = plan.ordered_clips()
    for clip in ordered:
        if not pathlib.Path(clip).is_file():
            raise AssemblyError(f"clip {clip} does not exist")

    # Refuse BEFORE encoding. The source durations are already knowable, and
    # spending an encode to discover a plan was short is spending it to learn
    # something a probe answers for free.
    source_total = sum(duration_of(clip) for clip in ordered)
    if source_total + DURATION_TOLERANCE_S < plan.min_duration_s:
        raise AssemblyTooShort(
            f"the plan's {len(ordered)} clips total {source_total:.2f}s, which "
            f"cannot reach the {plan.min_duration_s:.0f}s floor. Engagement "
            f"peaks at 15-30s [E], so a shorter cut is not a lesser version of "
            f"this post -- it is a different one. Generate another clip or "
            f"lengthen one; refusing rather than emitting a too-short cut."
        )

    normalized = [
        _normalize(pathlib.Path(clip), work / f"norm-{i:02d}.mp4")
        for i, clip in enumerate(ordered)
    ]
    joined = _concat(normalized, work / "joined.mp4", work)
    final = _mux_and_caption(joined, destination, plan=plan, work=work)

    duration = duration_of(final)
    if duration + DURATION_TOLERANCE_S < plan.min_duration_s:
        raise AssemblyTooShort(
            f"the assembled cut is {duration:.2f}s, below the "
            f"{plan.min_duration_s:.0f}s floor"
        )
    if duration - DURATION_TOLERANCE_S > plan.max_duration_s:
        raise AssemblyError(
            f"the assembled cut is {duration:.2f}s, above the "
            f"{plan.max_duration_s:.0f}s ceiling. Trim the plan rather than "
            f"letting the platform decide where to cut it."
        )

    cover = pathlib.Path(
        cover_path if cover_path is not None else destination.with_suffix(".cover.jpg")
    )
    cover_at = min(plan.cover_ts, max(0.0, duration - 0.1))
    extract_cover(final, cover, at_s=cover_at)

    return AssemblyResult(
        video=final,
        cover=cover,
        duration_s=duration,
        clip_order=ordered,
        hook=ordered[0],
        audio_source=plan.audio_source,
    )
