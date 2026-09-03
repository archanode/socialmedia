r"""
REQ-018 gate 5's VIDEO branch, and criterion 3's ENCODING half.

Two things close here that no earlier plan could close.

**Gate 5 on video.** 03-01 and 03-03 both left REQ-018 Partial and both named
the same reason: the requirement's own text says "`ffprobe` spec validation
against a hard-coded table (9:16, 1080x1920, H.264+AAC, duration and file size
within platform limits)", and the branch raised `ToolUnavailable` because
ffprobe was not installed. 03-05 installs it, so this file drives a
deliberately-failing artifact through the gate -- one per clause of the table,
each rendered for the purpose, so a violation is a real encode and not a mocked
probe response.

**C2PA survives encoding.** ROADMAP criterion 3 says the manifest survives
compositing AND encoding. 03-01 proved the compositing half on images
(`test_c2pa_embed.py::test_composite_then_sign_survives`). The encoding half is
here, in both directions: a signed assembled mp4 verifies, and signing BEFORE an
ffmpeg re-encode leaves `ManifestNotFound`. Measured on this machine
2026-09-03 -- the video analogue of 03-TOOLING-PROBE.md §4's image proof, with
the same conclusion: the manifest does not degrade and does not warn. It is
gone.

Every artifact here is synthesized locally. No generation credits.
"""

from __future__ import annotations

import pathlib
import subprocess

import pytest

from generation import assembly, c2pa_embed, qa_gates
from generation.assembly import AssemblyPlan, CaptionLine, assemble
from generation.c2pa_embed import ManifestMissing
from ops.install_ffmpeg import FFMPEG, require_toolchain


@pytest.fixture(scope="session", autouse=True)
def _toolchain():
    """Fail loudly rather than skipping -- see tests/test_assembly.py."""
    require_toolchain()


def render(
    dest: pathlib.Path,
    *,
    width: int = 1080,
    height: int = 1920,
    seconds: float = 18.0,
    vcodec: str = "libx264",
    audio: bool = True,
) -> pathlib.Path:
    """
    Render a clip to an exact spec. The deliberately-failing artifact generator.

    A real encode rather than a stubbed `ffprobe` response. A gate tested
    against a mocked probe asserts that the gate reads a dict correctly; this
    asserts that the gate rejects a file, which is the claim REQ-018 makes.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    args = [
        str(FFMPEG),
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size={width}x{height}:rate=30:duration={seconds}",
    ]
    if audio:
        args += [
            "-f",
            "lavfi",
            "-i",
            f"anullsrc=channel_layout=stereo:sample_rate=48000:d={seconds}",
            "-c:a",
            "aac",
            "-shortest",
        ]
    args += ["-c:v", vcodec, "-pix_fmt", "yuv420p"]
    if vcodec == "libvpx-vp9":
        # VP9 in mp4 is legal and is exactly the wrong-codec case we want.
        args += ["-b:v", "400k", "-deadline", "realtime", "-cpu-used", "8"]
    else:
        args += ["-preset", "ultrafast"]
    args += [str(dest)]
    subprocess.run(args, capture_output=True, check=True, timeout=600)
    return dest


@pytest.fixture(scope="module")
def compliant(tmp_path_factory) -> pathlib.Path:
    return render(tmp_path_factory.mktemp("spec") / "good.mp4")


# ---------------------------------------------------------------------------
# The gate passes what it should
# ---------------------------------------------------------------------------


def test_a_compliant_cut_passes_the_spec_gate(compliant):
    verdict = qa_gates._gate_spec(compliant)
    assert verdict.passed, verdict.detail["violations"]
    assert verdict.detail["kind"] == "video"
    assert verdict.detail["video_codec"] == "h264"
    assert verdict.detail["audio_codec"] == "aac"
    assert (verdict.detail["width"], verdict.detail["height"]) == (1080, 1920)


# ---------------------------------------------------------------------------
# ...and blocks a deliberately-failing artifact, one per clause
# ---------------------------------------------------------------------------


def test_a_1280x720_render_is_rejected_with_a_named_violation(tmp_path):
    """
    The plan's named failing artifact. Landscape 720p is the realistic mistake:
    it is what every default encoder profile produces.
    """
    clip = render(tmp_path / "landscape.mp4", width=1280, height=720)
    verdict = qa_gates._gate_spec(clip)

    assert not verdict.passed
    assert any("1280x720" in v and "1080x1920" in v for v in verdict.detail["violations"]), (
        verdict.detail["violations"]
    )


def test_a_vp9_render_is_rejected_with_a_named_violation(tmp_path):
    clip = render(tmp_path / "vp9.mp4", vcodec="libvpx-vp9", seconds=16.0)
    verdict = qa_gates._gate_spec(clip)

    assert not verdict.passed
    assert any("vp9" in v for v in verdict.detail["violations"]), verdict.detail[
        "violations"
    ]


def test_a_cut_with_no_audio_stream_is_rejected(tmp_path):
    """
    "Silent" means a silent track, not no track.

    A cut with no audio stream at all is treated differently by each platform's
    player and by at least one of them as a malformed upload -- and REQ-026's
    silent path deliberately muxes an `anullsrc` track for exactly this reason,
    so an audio-less file means the mux step was skipped.
    """
    clip = render(tmp_path / "mute.mp4", audio=False)
    verdict = qa_gates._gate_spec(clip)

    assert not verdict.passed
    assert any("no audio stream" in v for v in verdict.detail["violations"])


def test_a_too_short_cut_is_rejected(tmp_path):
    clip = render(tmp_path / "blink.mp4", seconds=1.5)
    verdict = qa_gates._gate_spec(clip)

    assert not verdict.passed
    assert any("below" in v and "duration" in v for v in verdict.detail["violations"])


def test_every_violation_is_collected_not_just_the_first(tmp_path):
    """
    A verdict reading "failed" sends an operator looking. A verdict naming three
    problems tells them what the encoder did.
    """
    clip = render(tmp_path / "everything.mp4", width=640, height=480, seconds=1.0, audio=False)
    verdict = qa_gates._gate_spec(clip)

    assert not verdict.passed
    assert len(verdict.detail["violations"]) >= 3


# ---------------------------------------------------------------------------
# Per-channel limits are table ROWS, and the default is the strictest
# ---------------------------------------------------------------------------


def test_the_default_row_is_the_strictest_not_the_most_permissive():
    """
    An unknown channel judged leniently is a gate that gets weaker every time
    somebody adds a platform and forgets the table.
    """
    default = qa_gates.VIDEO_LIMITS[qa_gates.STRICTEST_LIMITS]
    for name, row in qa_gates.VIDEO_LIMITS.items():
        if name == qa_gates.STRICTEST_LIMITS:
            continue
        assert default["max_duration_s"] <= row["max_duration_s"], name
        assert default["max_bytes"] <= row["max_bytes"], name


def test_the_platform_selects_the_limit_row(tmp_path):
    """65s passes TikTok's 600s row and fails the 60s default."""
    clip = render(tmp_path / "long.mp4", seconds=65.0)

    default_verdict = qa_gates._gate_spec(clip)
    assert not default_verdict.passed
    assert default_verdict.detail["limits"] == qa_gates.STRICTEST_LIMITS

    tiktok_verdict = qa_gates._gate_spec(clip, platform="tiktok")
    assert tiktok_verdict.passed, tiktok_verdict.detail["violations"]
    assert tiktok_verdict.detail["limits"] == "tiktok"


def test_an_unknown_platform_falls_back_to_the_default_row(tmp_path):
    clip = render(tmp_path / "long2.mp4", seconds=65.0)
    verdict = qa_gates._gate_spec(clip, platform="myspace")
    assert not verdict.passed
    assert verdict.detail["limits"] == qa_gates.STRICTEST_LIMITS


# ---------------------------------------------------------------------------
# The gate still REFUSES rather than guessing when ffprobe is gone
# ---------------------------------------------------------------------------


def test_the_gate_refuses_rather_than_reporting_green_without_ffprobe(
    tmp_path, monkeypatch
):
    """
    03-01's reasoning survives the tool arriving.

    A video silently passing an image spec check is a gate that reports green
    while checking nothing -- worse than no gate, because it is believed. That
    is true whether ffprobe is missing because nobody installed it or because
    somebody deleted it.
    """
    from ops.install_ffmpeg import FfmpegUnavailable

    def gone(_path):
        raise FfmpegUnavailable("ffprobe.exe did not answer -version")

    monkeypatch.setattr(assembly, "probe", gone)

    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"not really a video")
    with pytest.raises(qa_gates.ToolUnavailable):
        qa_gates._gate_spec(clip)


# ---------------------------------------------------------------------------
# The full five-gate pass over an assembled cut
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def assembled(tmp_path_factory):
    root = tmp_path_factory.mktemp("assembled")
    clips = tuple(
        render(root / f"src-{i}.mp4", width=720, height=1280, seconds=6.0)
        for i in range(3)
    )
    plan = AssemblyPlan(
        clips=clips,
        hook_index=0,
        captions=(CaptionLine("Deal yourself in", 0.5, 6.0),),
        cover_ts=1.5,
    )
    return assemble(plan, root / "cut.mp4", work_dir=root / "work")


def test_an_assembled_cut_lands_a_spec_verdict_in_qa_json(assembled):
    """
    The gate engine end to end on video, with a stub classifier.

    The engine reduces a cut to one still for the four gates that can only read
    a picture, and the spec gate reads the cut itself -- so this asserts both
    that all five verdicts land and that the spec one is the VIDEO verdict.
    """
    from generation.qa_gates import SafetyResult, VisionQAResult

    def classifier(image_path, *, schema, prompt, **kwargs):
        if schema is VisionQAResult:
            return VisionQAResult(
                garbled_text=False,
                visible_artifacts=False,
                warped_logo=False,
                brand_color_match=True,
                aesthetic_score=8,
            )
        return SafetyResult(
            contains_minor=False, nsfw=False, gambling_positioning_violation=False
        )

    verdicts = qa_gates.run_gates(assembled.video, classifier=classifier)

    assert set(qa_gates.GATE_ORDER) <= set(verdicts)
    assert verdicts["spec"]["kind"] == "video"
    assert verdicts["spec"]["passed"] is True
    assert qa_gates.all_passed(verdicts)


def test_a_failing_spec_short_circuits_the_model_gates_on_video(tmp_path):
    """
    The cost property, on the video lane. A wrong-resolution cut must not reach
    a model, and a video frame extraction is not free either.
    """
    calls: list[str] = []

    def classifier(*args, **kwargs):
        calls.append("called")
        raise AssertionError("the model must not be reached after a spec failure")

    clip = render(tmp_path / "landscape.mp4", width=1280, height=720)
    verdicts = qa_gates.run_gates(clip, classifier=classifier)

    assert calls == []
    assert verdicts["spec"]["passed"] is False
    for later in ("phash", "vision_qa", "aesthetic", "safety"):
        assert verdicts[later]["skipped"] is True
    assert not qa_gates.all_passed(verdicts)


# ---------------------------------------------------------------------------
# Criterion 3's ENCODING half
# ---------------------------------------------------------------------------


def test_a_signed_assembled_mp4_verifies(assembled, tmp_path):
    """
    Criterion 3, the half 03-01 could not reach: the manifest survives an
    ffmpeg-encoded container, not only a Pillow-composited JPEG.
    """
    signed = c2pa_embed.embed_manifest(
        assembled.video,
        tmp_path / "signed.mp4",
        model="video_test",
        prompt_digest=c2pa_embed.digest_prompt("a card table"),
    )
    read_back = c2pa_embed.verify_manifest(signed)

    assert read_back["validation_state"] == "Valid"
    assert read_back["digital_source_type"] == (
        c2pa_embed.COMPOSITE_WITH_TRAINED_ALGORITHMIC_MEDIA
    )
    # The [M] boundary, restated where a video reader will meet it: a valid
    # signature against our own self-signed chain is NOT a platform AI label.
    assert read_back["platform_recognised_disclosure"] is None


def test_sign_then_reencode_destroys_the_manifest(assembled, tmp_path):
    """
    Why C2PA must be the LAST write on the video lane too.

    The video analogue of 03-TOOLING-PROBE.md §4's image proof, measured on this
    machine 2026-09-03. The manifest does not degrade and does not warn -- it is
    simply not there, and every function in the chain still returns success.

    This test fails if `generate_variant` is ever reordered to embed before the
    final encode, which is the only reason it is worth its runtime.
    """
    signed = c2pa_embed.embed_manifest(
        assembled.video,
        tmp_path / "signed-first.mp4",
        model="video_test",
        prompt_digest="deadbeef",
    )
    assert c2pa_embed.verify_manifest(signed)["validation_state"] == "Valid"

    reencoded = tmp_path / "reencoded.mp4"
    subprocess.run(
        [
            str(FFMPEG), "-y", "-i", str(signed),
            "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac",
            str(reencoded),
        ],
        capture_output=True,
        check=True,
        timeout=600,
    )

    with pytest.raises(ManifestMissing) as excinfo:
        c2pa_embed.verify_manifest(reencoded)
    assert "ManifestNotFound" in str(excinfo.value)


def test_the_cover_frame_is_not_signed_and_does_not_pretend_to_be(assembled):
    """
    Only the published bytes carry provenance.

    The cover frame is a derived thumbnail, not the artifact, and a manifest on
    it would assert provenance over something nobody publishes as a creative.
    Asserting the absence keeps a later change from quietly signing two files
    and leaving one of them stale.
    """
    with pytest.raises(ManifestMissing):
        c2pa_embed.verify_manifest(assembled.cover)
