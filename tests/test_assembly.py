r"""
Shot assembly on synthesized clips: hook-first, 15-30s, captions, cover frame.

Zero generation credits are spent here. Every clip is produced locally by
ffmpeg's own `color=` and `testsrc=` lavfi sources -- a **committed generation
script** (`synthesize_clip` below) rather than committed binaries, so the
fixtures are reproducible, reviewable in a diff, and cannot rot into "some mp4
somebody put in the repo in 2026".

The assertions that matter are the ones about PIXELS and PROBES, not about
arguments. `assemble` could be asserted by spying on the ffmpeg argv it builds,
and that test would pass for a command that produces nothing -- so hook-first is
asserted by extracting the frame at t=0.5s and reading its colour, and captions
are asserted by rendering the same plan twice, with and without them, and
comparing the caption REGION of the two frames. ffmpeg is the only authority on
whether a filtergraph did what we meant, so the tests ask ffmpeg.

Clip colours are deliberately saturated primaries: after H.264 4:2:0 encoding a
pure red is not exactly (255,0,0), so the assertions are "which primary
dominates", not an exact tuple. Asserting the tuple would be asserting the
encoder's rounding.
"""

from __future__ import annotations

import pathlib
import subprocess

import pytest
from PIL import Image

from generation import assembly, qa_gates
from generation.assembly import (
    SILENT,
    AssemblyError,
    AssemblyPlan,
    AssemblyTooShort,
    AudioRightsRefused,
    CaptionLine,
    assemble,
)
from ops.install_ffmpeg import FFMPEG, require_toolchain


@pytest.fixture(scope="session", autouse=True)
def _toolchain():
    """
    Fail LOUDLY, not by skipping, when the toolchain is absent.

    A skip here would report a green suite on a machine where none of REQ-018's
    video clause is actually checked, which is the failure mode this whole plan
    exists to close. `require_toolchain` raises with the exact install command.
    """
    require_toolchain()


# ---------------------------------------------------------------------------
# The committed clip generator
# ---------------------------------------------------------------------------


def synthesize_clip(
    dest: pathlib.Path,
    *,
    color: str = "red",
    seconds: float = 6.0,
    width: int = 720,
    height: int = 1280,
    with_audio: bool = False,
) -> pathlib.Path:
    """
    One flat-colour clip. Stands in for a Higgsfield video generation.

    Deliberately 720x1280 rather than the 1080x1920 target: `_normalize` has to
    be doing real work for the spec gate's pass to mean anything. A fixture
    already at the target resolution would let a broken normalize step slip
    through every assertion in this file.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    args = [
        str(FFMPEG),
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"color=c={color}:size={width}x{height}:rate=30:duration={seconds}",
    ]
    if with_audio:
        args += [
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:duration={seconds}",
            "-c:a",
            "aac",
        ]
    args += [
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-shortest",
        str(dest),
    ]
    subprocess.run(args, capture_output=True, check=True, timeout=180)
    return dest


def frame_at(video: pathlib.Path, t: float, dest: pathlib.Path) -> Image.Image:
    subprocess.run(
        [str(FFMPEG), "-y", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1", str(dest)],
        capture_output=True,
        check=True,
        timeout=120,
    )
    return Image.open(dest).convert("RGB")


def dominant_primary(image: Image.Image) -> str:
    """Which of R/G/B dominates the centre of the frame."""
    r, g, b = image.getpixel((image.width // 2, image.height // 2))
    return {0: "red", 1: "green", 2: "blue"}[max(range(3), key=lambda i: (r, g, b)[i])]


@pytest.fixture(scope="module")
def clips(tmp_path_factory) -> dict[str, pathlib.Path]:
    root = tmp_path_factory.mktemp("clips")
    return {
        "red": synthesize_clip(root / "red.mp4", color="red"),
        "green": synthesize_clip(root / "green.mp4", color="green"),
        "blue": synthesize_clip(root / "blue.mp4", color="blue"),
        "short": synthesize_clip(root / "short.mp4", color="red", seconds=3.0),
    }


CAPTIONS = (
    # Hostile on purpose: `%{...}` is an ffmpeg expansion sequence, `'` ends a
    # quoted option, `:` separates options and `\` is the escape character.
    # None of it may reach the filtergraph -- captions go to files (T-03-18).
    CaptionLine("Deal yourself in for 100%{free}", 0.5, 6.0),
    CaptionLine(r"Meld, knock, win: C:\ 'quoted' text", 6.0, 12.0),
)


@pytest.fixture(scope="module")
def captioned_cut(tmp_path_factory, clips):
    """
    One 18s cut, hook = green, captions burned. Shared across assertions.

    Module-scoped because an assemble is ~10 seconds of real encoding and six
    assertions about one artifact do not need six artifacts.
    """
    out = tmp_path_factory.mktemp("cut")
    plan = AssemblyPlan(
        clips=(clips["red"], clips["green"], clips["blue"]),
        hook_index=1,
        captions=CAPTIONS,
        cover_ts=2.0,
    )
    return assemble(plan, out / "cut.mp4", work_dir=out / "work")


# ---------------------------------------------------------------------------
# Hook-first: a property of the plan, asserted on the pixels
# ---------------------------------------------------------------------------


def test_ordered_clips_hoists_the_hook_without_reshuffling_the_rest(clips):
    plan = AssemblyPlan(
        clips=(clips["red"], clips["green"], clips["blue"]), hook_index=1
    )
    assert plan.ordered_clips() == (clips["green"], clips["red"], clips["blue"])


def test_the_hook_clip_opens_the_assembled_cut(captioned_cut, tmp_path):
    """
    Criterion 5's "hook in the first 1-3 seconds", read off the frame.

    `ordered_clips()` returning the right tuple is necessary and not sufficient:
    the concat step could reverse it, the normalize step could drop one, and the
    tuple assertion would stay green through both.
    """
    opening = frame_at(captioned_cut.video, 0.5, tmp_path / "t05.png")
    assert dominant_primary(opening) == "green"

    # ...and the non-hook clips still follow, in their original order.
    assert dominant_primary(frame_at(captioned_cut.video, 8.0, tmp_path / "t8.png")) == "red"
    assert dominant_primary(frame_at(captioned_cut.video, 14.0, tmp_path / "t14.png")) == "blue"


# ---------------------------------------------------------------------------
# Duration: inside the window, or refused
# ---------------------------------------------------------------------------


def test_the_cut_lands_inside_the_15_to_30_second_window(captioned_cut):
    assert 15.0 <= captioned_cut.duration_s <= 30.0


def test_a_plan_that_cannot_reach_15s_is_refused_rather_than_emitted(clips, tmp_path):
    """
    Refused BEFORE the encode, which is why the output must not exist.

    Emitting a 6-second cut and letting the spec gate reject it downstream
    spends a full encode to learn something a probe answers for free -- and it
    reports the failure at a layer that cannot explain it.
    """
    plan = AssemblyPlan(clips=(clips["short"],), hook_index=0)
    out = tmp_path / "tooshort.mp4"
    with pytest.raises(AssemblyTooShort) as excinfo:
        assemble(plan, out, work_dir=tmp_path / "work")
    assert "15s floor" in str(excinfo.value)
    assert not out.exists()


def test_a_cut_over_the_ceiling_is_refused(clips, tmp_path):
    plan = AssemblyPlan(
        clips=(clips["red"], clips["green"], clips["blue"]),
        hook_index=0,
        max_duration_s=10.0,
        min_duration_s=5.0,
    )
    with pytest.raises(AssemblyError) as excinfo:
        assemble(plan, tmp_path / "long.mp4", work_dir=tmp_path / "work")
    assert "ceiling" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Captions, asserted against a captionless render of the SAME plan
# ---------------------------------------------------------------------------


def test_burned_captions_change_the_caption_region_and_nothing_else(
    tmp_path_factory, clips, captioned_cut
):
    """
    Two renders of one plan, differing only in `captions`.

    Comparing the caption band against a captionless twin is what makes this an
    assertion about BURN-IN rather than about the command line. The control
    region -- the top third, where no caption is drawn -- must be unchanged, so
    a filter that tinted the whole frame could not pass by making everything
    different.
    """
    out = tmp_path_factory.mktemp("bare")
    bare_plan = AssemblyPlan(
        clips=(clips["red"], clips["green"], clips["blue"]),
        hook_index=1,
        captions=(),
        cover_ts=2.0,
    )
    bare = assemble(bare_plan, out / "bare.mp4", work_dir=out / "work")

    at = 3.0  # inside the first caption's window
    with_caption = frame_at(captioned_cut.video, at, out / "with.png")
    without = frame_at(bare.video, at, out / "without.png")
    assert with_caption.size == without.size

    def band(image, top_frac, bottom_frac):
        top = int(image.height * top_frac)
        bottom = int(image.height * bottom_frac)
        return image.crop((0, top, image.width, bottom)).tobytes()

    # The caption block is CENTRED at CAPTION_BAND_CENTER_RATIO of the frame
    # height -- the lower-middle third -- so the pixels differ in a band
    # around that line and nowhere near the frame's edges.
    center = assembly.CAPTION_BAND_CENTER_RATIO
    caption_band_differs = band(with_caption, center - 0.08, center + 0.08) != band(
        without, center - 0.08, center + 0.08
    )
    assert caption_band_differs, "no burned caption found in the caption band"

    control = band(with_caption, 0.05, 0.20) == band(without, 0.05, 0.20)
    assert control, (
        "the top of the frame changed too -- whatever differed in the caption "
        "band was not a caption"
    )

    # The BOTTOM band belongs to the platform's UI (Reels caption, audio
    # attribution, action rail -- `compositing.py`'s story layout models the
    # same fact for stills). The old position, `y = h - text_h - 220`, put the
    # burned text exactly there, where the platform covers it. Nothing we
    # draw may live in it.
    bottom_untouched = band(with_caption, 0.85, 0.99) == band(without, 0.85, 0.99)
    assert bottom_untouched, (
        "a burned caption reached the bottom UI band -- Reels chrome covers "
        "whatever is drawn there"
    )


def test_caption_text_never_reaches_the_filtergraph(tmp_path, clips):
    """
    T-03-18, first half: the copy goes to files, not into the graph.

    The `%{...}` in the fixture is the case that matters. `expansion=none` is
    what stops ffmpeg evaluating a sequence in copy we did not write, and
    `textfile=` is what stops the copy being in the graph to evaluate.
    """
    work = tmp_path / "work"
    work.mkdir()
    graph = assembly._caption_filters(CAPTIONS, work, None)

    assert "100%{free}" not in graph
    assert "'quoted'" not in graph
    assert "expansion=none" in graph
    # The text landed in files instead.
    written = sorted(p.read_text(encoding="utf-8") for p in work.glob("caption-*.txt"))
    assert written == sorted(c.text for c in CAPTIONS)


def test_the_filtergraph_contains_only_generated_basenames(tmp_path):
    r"""
    T-03-18, second half: no PATH reaches the graph either.

    Two escaping helpers were written for this and ffmpeg rejected both (see
    `_graph_name`). The property that replaced them is checkable in one line:
    every name in the graph is a bare basename from `[A-Za-z0-9._-]`, so there
    is no separator, drive letter, quote or space for a grammar with two
    unescaping levels to disagree about.
    """
    work = tmp_path / "O'Brien's work"
    work.mkdir()
    font = tmp_path / "Brand's Font.ttf"
    font.write_bytes(b"not really a font")

    graph = assembly._caption_filters(CAPTIONS, work, font)

    assert "O'Brien" not in graph
    assert "Brand's" not in graph
    assert ":\\" not in graph and ":/" not in graph
    assert "textfile=caption-0.txt" in graph
    assert "fontfile=font.ttf" in graph
    # The font was COPIED in under the boring name the graph uses.
    assert (work / "font.ttf").read_bytes() == b"not really a font"


def test_a_name_outside_the_safe_alphabet_is_refused_not_escaped(tmp_path):
    with pytest.raises(assembly.FiltergraphUnsafe):
        assembly._graph_name("caption'0.txt")


def test_a_real_cut_assembles_from_a_hostile_directory_name(tmp_path):
    r"""
    The end-to-end proof, run through ffmpeg rather than argued.

    `C:\Users\O'Brien\My Videos` is the realistic Windows case, and it is where
    both escaping attempts died -- the first with `No such filter: '0.500'`, the
    second by silently dropping the apostrophes and failing to open
    `.../OBriens clips/work/caption-0.txt`. The path still reaches ffmpeg here,
    as `cwd` and in argv; it just never reaches the filter grammar.
    """
    nasty = tmp_path / "O'Brien's clips"
    nasty.mkdir()
    plan = AssemblyPlan(
        clips=(
            synthesize_clip(nasty / "a.mp4", color="red", seconds=8.0),
            synthesize_clip(nasty / "b.mp4", color="blue", seconds=8.0),
        ),
        hook_index=0,
        captions=(CaptionLine("hello", 0.5, 4.0),),
    )
    result = assemble(plan, nasty / "cut.mp4", work_dir=nasty / "work")
    assert result.video.is_file()
    assert result.duration_s >= 15.0


# ---------------------------------------------------------------------------
# Cover frame
# ---------------------------------------------------------------------------


def test_the_cover_frame_is_a_jpeg_at_the_target_resolution(captioned_cut):
    with Image.open(captioned_cut.cover) as im:
        assert im.format == "JPEG"
        assert im.size == (assembly.TARGET_WIDTH, assembly.TARGET_HEIGHT)


def test_the_cover_is_cut_at_the_plans_timestamp(captioned_cut):
    """cover_ts=2.0 is inside the hook clip, so the cover must be the hook."""
    with Image.open(captioned_cut.cover) as im:
        assert dominant_primary(im.convert("RGB")) == "green"


def test_a_cover_timestamp_past_the_end_does_not_yield_an_empty_file(
    captioned_cut, tmp_path
):
    """
    ffmpeg exits 0 and writes nothing when asked to seek past the end.

    That is the one ffmpeg failure that does not look like one, and a zero-byte
    cover would travel all the way to a publish payload before anybody noticed.
    """
    with pytest.raises(AssemblyError):
        assembly.extract_cover(
            captioned_cut.video, tmp_path / "past.jpg", at_s=9999.0
        )


# ---------------------------------------------------------------------------
# REQ-026's structural half, at construction
# ---------------------------------------------------------------------------


def test_an_uncontrolled_audio_source_is_refused_at_construction(clips):
    """
    There is no third audio path, and the refusal happens before any encode.

    A check at mux time fires after the clips are generated and the credits are
    spent, which makes it a report rather than a gate.
    """
    with pytest.raises(AudioRightsRefused) as excinfo:
        AssemblyPlan(
            clips=(clips["red"],),
            audio_source="tiktok_music:7284719",
            audio_path=pathlib.Path("whatever.m4a"),
        )
    assert "cross-posted" in str(excinfo.value)


def test_the_silent_sentinel_is_a_first_class_audio_source(clips):
    plan = AssemblyPlan(clips=(clips["red"],), audio_source=SILENT)
    assert plan.audio_source == SILENT


def test_a_silent_plan_carrying_an_audio_file_is_refused(clips, tmp_path):
    with pytest.raises(AudioRightsRefused):
        AssemblyPlan(
            clips=(clips["red"],), audio_source=SILENT, audio_path=tmp_path / "vo.wav"
        )


def test_a_generation_job_reference_with_no_id_traces_to_nothing(clips, tmp_path):
    with pytest.raises(AudioRightsRefused):
        AssemblyPlan(
            clips=(clips["red"],),
            audio_source="generation_job:",
            audio_path=tmp_path / "vo.wav",
        )


def test_a_silent_cut_still_carries_a_silent_aac_track(captioned_cut):
    """
    "Silent" means a silent track, not no track.

    A cut with no audio stream is treated differently by each platform's player
    and by at least one of them as a malformed upload -- and the spec gate
    fails it, which is asserted separately in test_qa_gates_spec.py.
    """
    streams = {s["codec_type"]: s for s in assembly.probe(captioned_cut.video)["streams"]}
    assert streams["audio"]["codec_name"] == "aac"
    assert captioned_cut.audio_source == SILENT


# ---------------------------------------------------------------------------
# Even caption windows (the silent-cut fallback)
# ---------------------------------------------------------------------------


def test_even_caption_windows_tile_the_whole_duration():
    windows = assembly.even_caption_windows(["a", "b", "c"], 18.0)
    assert [(w.start_s, w.end_s) for w in windows] == [
        (0.0, 6.0),
        (6.0, 12.0),
        (12.0, 18.0),
    ]


def test_even_caption_windows_of_nothing_is_nothing():
    assert assembly.even_caption_windows([], 18.0) == ()


# ---------------------------------------------------------------------------
# Transcript-derived caption timing
# ---------------------------------------------------------------------------


def words(*spec):
    """`("deal", 1.0, 1.4)` -> a TranscribedWord. The transcriber's output shape."""
    return [assembly.TranscribedWord(text=t, start_s=s, end_s=e) for t, s, e in spec]


def test_captions_are_timed_to_when_the_words_were_actually_spoken():
    """
    The point of transcribing at all: an even split drifts from speech.

    The seam is injected, so this tests the ALIGNMENT -- which is the part with
    the interesting failure modes -- without a model download.
    """
    transcript = words(
        ("Deal", 1.0, 1.4),
        ("yourself", 1.4, 1.9),
        ("in", 1.9, 2.1),
        ("Meld", 4.0, 4.4),
        ("and", 4.4, 4.6),
        ("knock", 4.6, 5.2),
    )
    result = assembly.caption_windows_from_audio(
        "unused.mp3",
        ["Deal yourself in", "Meld and knock"],
        total_duration_s=18.0,
        transcriber=lambda path: transcript,
    )

    assert [(round(c.start_s, 2), round(c.end_s, 2)) for c in result] == [
        (1.0, 2.1),
        (4.0, 5.2),
    ]
    # Nowhere near the even split, which is the whole reason to do this.
    assert result[0].end_s < 9.0


def test_punctuation_and_case_do_not_break_alignment():
    """Whisper returns 'Deal,' where the script says 'Deal'."""
    transcript = words(("Deal,", 1.0, 1.4), ("MELD!", 2.0, 2.6))
    result = assembly.caption_windows_from_audio(
        "unused.mp3",
        ["deal", "Meld"],
        total_duration_s=10.0,
        transcriber=lambda path: transcript,
    )
    assert round(result[0].start_s, 2) == 1.0
    assert round(result[1].start_s, 2) == 2.0


def test_an_unmatchable_line_falls_back_WHOLLY_to_the_even_split():
    """
    All or nothing, and the reason is what partial alignment looks like.

    Captions that are right for a while and then quietly wrong are harder to
    notice and harder to diagnose than uniformly approximate ones -- and a
    partial alignment tends to overlap, putting two captions on screen at once,
    which a viewer sees immediately and a test does not.
    """
    transcript = words(("Deal", 1.0, 1.4), ("yourself", 1.4, 1.9))
    lines = ["Deal yourself", "something never spoken"]
    result = assembly.caption_windows_from_audio(
        "unused.mp3", lines, total_duration_s=18.0, transcriber=lambda path: transcript
    )

    assert result == assembly.even_caption_windows(lines, 18.0)


def test_a_transcription_failure_falls_back_rather_than_crashing():
    """
    A missing model or an unreadable track must not fail a whole generation.

    The captions are the content on a muted feed; approximate windows publish,
    and an exception does not.
    """

    def broken(path):
        raise RuntimeError("could not download the model")

    lines = ["one", "two"]
    result = assembly.caption_windows_from_audio(
        "unused.mp3", lines, total_duration_s=12.0, transcriber=broken
    )
    assert result == assembly.even_caption_windows(lines, 12.0)


def test_an_empty_transcript_falls_back():
    lines = ["one", "two"]
    assert assembly.caption_windows_from_audio(
        "unused.mp3", lines, total_duration_s=12.0, transcriber=lambda path: []
    ) == assembly.even_caption_windows(lines, 12.0)


def test_alignment_never_looks_arbitrarily_far_ahead():
    """
    A mis-transcribed word must not let a line match something much later.

    A caption that appears twenty words after it was spoken looks deliberate,
    which is worse than one on an even split. The lookahead bound is what stops
    it, so the fallback fires instead.
    """
    transcript = words(*[(f"filler{i}", float(i), float(i) + 0.4) for i in range(40)])
    transcript += words(("target", 40.0, 40.5))
    lines = ["target"]

    result = assembly.caption_windows_from_audio(
        "unused.mp3", lines, total_duration_s=45.0, transcriber=lambda path: transcript
    )
    assert result == assembly.even_caption_windows(lines, 45.0)


def test_with_no_transcriber_the_windows_are_the_even_split():
    """
    There is no default transcriber, and this pins that as a decision.

    faster-whisper 1.2.1 installs clean on this machine's Python 3.14.3 and then
    SEGFAULTS constructing a WhisperModel -- `Windows fatal exception: access
    violation`, exit 139, measured 2026-09-03 both under pytest and in a bare
    script with ctranslate2 4.8.2.

    A segfault is not an exception. The fallback in
    `caption_windows_from_audio` cannot catch it, so a default that imported
    faster-whisper would advertise a guarantee that is false for the one failure
    this machine actually produces -- and in an unattended scheduler that is a
    3am process death with no traceback. See the block above the function.

    This test exists so that restoring a default transcriber is a deliberate act
    that turns something red, rather than a tidy-up somebody does on a Friday.
    """
    lines = ["one", "two", "three"]
    assert assembly.caption_windows_from_audio(
        "unused.mp3", lines, total_duration_s=18.0
    ) == assembly.even_caption_windows(lines, 18.0)

    assert not hasattr(assembly, "transcribe_words"), (
        "a default transcriber is back. faster-whisper segfaults on this "
        "Python; if that has been fixed or replaced, prove it in a slow test "
        "and update the block above caption_windows_from_audio -- do not "
        "re-add a default whose failure mode kills the process."
    )
