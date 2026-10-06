r"""
The video lane is WIRED into `generate_variant`, not merely available beside it.

Why this file exists
---------------------
`tests/test_assembly.py` proves `assemble` works. Every one of its assertions
would stay green if `generate_variant` never called it -- a module tested in
isolation and a module wired into production look identical in a green suite.
That was the plan check's named BLOCKER for this plan, and it is the same shape
as 03-03's unwired caption filter, which 03-04 had to come back and connect.

So this file asserts the CONNECTION and the ORDER, not the parts:

    submit/poll (once per clip) -> assemble -> gates -> C2PA -> verify

The order is observed at the seams by wrapping the real functions, because
"the output is an mp4" is satisfied by half a dozen wrong pipelines. Two
orderings in that sequence are contractual rather than stylistic:

  * **C2PA after every encode.** `assemble` runs several ffmpeg passes, and a
    signed mp4 re-encoded by ffmpeg reads back `ManifestNotFound` (measured,
    `test_qa_gates_spec.py`). If the embed ever moves before the assembly, this
    file goes red -- which is the only reason it is worth its runtime.
  * **The ledger before the platform call**, once per clip. REQ-009's rule does
    not get weaker because a variant now costs three generations instead of one.

No credits are spent. The fake port returns locally synthesized clips.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
from decimal import Decimal

import pytest

from generation import assembly, c2pa_embed, compositing, pipeline, qa_gates, voices
from generation.compositing import BrandKit
from generation.qa_gates import SafetyResult, VisionQAResult
from ops.install_ffmpeg import FFMPEG, require_toolchain
from tests.conftest import NO_SANDBOX_PANEL

ASSET = "ginrummysuper"

SCENE = "an autumn card table still life, warm afternoon light, no people"
CLIP_PROMPTS = (
    "a fanned deck of cards face down on worn oak, warm light, no people",
    "a cup of tea beside the deck, steam rising, amber palette, no people",
    "an open window, autumn leaves outside, forest-green curtain, no people",
)
CAPTION_LINES = ("Deal yourself in", "Meld and knock", "Play free today")


@pytest.fixture(scope="session", autouse=True)
def _toolchain():
    require_toolchain()


def synthesize_clip(dest: pathlib.Path, *, color: str, seconds: float = 6.0):
    dest.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            str(FFMPEG), "-y", "-f", "lavfi",
            "-i", f"color=c={color}:size=720x1280:rate=30:duration={seconds}",
            "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            str(dest),
        ],
        capture_output=True,
        check=True,
        timeout=180,
    )
    return dest


@pytest.fixture(scope="module")
def clip_files(tmp_path_factory) -> list[pathlib.Path]:
    root = tmp_path_factory.mktemp("videoclips")
    return [
        synthesize_clip(root / "c0.mp4", color="red"),
        synthesize_clip(root / "c1.mp4", color="green"),
        synthesize_clip(root / "c2.mp4", color="blue"),
    ]


class VideoPort:
    """
    A `GenerationPort` that hands back one synthesized clip per submit.

    Records every call so the test can assert HOW MANY generations a three-shot
    plan performs -- a lane that quietly generated once and looped the clip
    would produce a plausible 18 second cut for a third of the credits and a
    third of the content.
    """

    def __init__(self, clips: list[pathlib.Path]) -> None:
        self.clips = clips
        self.calls: list[str] = []
        self._submits = 0
        self._urls: dict[str, pathlib.Path] = {}

    def cost(self, job_type, prompt, **params):
        self.calls.append("cost")
        return Decimal("8")  # Kling 3.0 1080p, 8 credits / 5s

    def submit(self, request):
        self.calls.append("submit")
        job_id = f"job-{self._submits}"
        self._urls[job_id] = self.clips[self._submits % len(self.clips)]
        self._submits += 1
        return {"job_id": job_id, "job_ids": [job_id], "raw": [job_id]}

    def poll(self, job_id):
        self.calls.append("poll")
        return {
            "id": job_id,
            "status": "completed",
            "result_url": self._urls[job_id].as_uri(),
            "job_type": "text2video_kling3_0",
        }


@pytest.fixture(autouse=True)
def local_file_download(monkeypatch):
    """`httpx` does not speak `file://`; 03-06's live pass covers the real path."""
    import urllib.request

    def fake_download(url: str, dest: pathlib.Path) -> pathlib.Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url) as fh:  # noqa: S310 - file:// in-test only
            dest.write_bytes(fh.read())
        return dest

    monkeypatch.setattr(pipeline, "_download", fake_download)


def passing_classifier(image_path, *, schema, prompt, **kwargs):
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


@pytest.fixture()
def asset_and_item(clean_b5_tables, db_conn):
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, 'Gin Rummy Super', 'mobile gaming', 'active') RETURNING id",
        (ASSET,),
    ).fetchone()[0]
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video_post', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    return asset_id, item_id


def run_video(db_conn, item_id, port, tmp_path, **kwargs):
    kwargs.setdefault("classifier", passing_classifier)
    kwargs.setdefault("clip_prompts", CLIP_PROMPTS)
    # Not about the sandbox; see `tests.conftest.NO_SANDBOX_PANEL`.
    kwargs.setdefault("sandbox_personas", NO_SANDBOX_PANEL)
    result = pipeline.generate_variant(
        db_conn,
        content_item_id=item_id,
        kind="video",
        job_type="text2video_kling3_0",
        scene_prompt=SCENE,
        hook_clip_index=1,
        caption_lines=CAPTION_LINES,
        brand_kit=BrandKit(palette={"headline": "#FFFFFF", "cta": "#F5C542"}),
        headline="Deal yourself in",
        cta="Play free today",
        port=port,
        work_dir=tmp_path / "work",
        poll_interval_s=0,
        **kwargs,
    )
    return result


# ---------------------------------------------------------------------------
# 1. The lane produces an ASSEMBLED artifact, not a raw clip
# ---------------------------------------------------------------------------


def test_the_variants_asset_is_the_assembled_cut_not_a_generated_clip(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """
    The whole point of the wiring, checked on the artifact.

    A lane that generated three clips and uploaded the first would return an
    mp4, write a variant row, and pass every gate. The distinguishing facts are
    the DURATION (18s, not 6s) and the resolution (normalized to 1080x1920 from
    720x1280 sources).
    """
    port = VideoPort(clip_files)
    result = run_video(db_conn, asset_and_item[1], port, tmp_path)

    assert result["kind"] == "video"
    assert result["duration_s"] >= 15.0
    assert result["is_selected"] is True

    signed = pathlib.Path(result["asset_path"])
    streams = {
        s["codec_type"]: s for s in assembly.probe(signed)["streams"]
    }
    assert (streams["video"]["width"], streams["video"]["height"]) == (1080, 1920)
    assert streams["audio"]["codec_name"] == "aac"

    # The path RECORDED for publish is the SIGNED cut, not the composite, not a
    # raw clip, and not a URL. `publish.upload.upload_asset` reads this column
    # and refuses anything that is not a file on this machine (CR-01).
    recorded = db_conn.execute(
        "SELECT asset_path FROM content_variants WHERE id = %s",
        (result["variant_id"],),
    ).fetchone()[0]
    assert recorded == result["asset_path"]
    assert pathlib.Path(recorded).is_file()


class ResumingVideoPort(VideoPort):
    """
    A port for the SECOND process: it polls handles it never submitted.

    `VideoPort.poll` looks the handle up in a dict its own `submit` filled, which
    is right for a single run and wrong for a resume -- a fresh process has no
    memory of the submit, which is the entire reason the handle is persisted.
    Resolving the clip from the handle instead is what lets `calls.count("submit")
    == 0` mean "nothing was resubmitted" rather than "the port could not cope".
    """

    def poll(self, job_id):
        self.calls.append("poll")
        index = int(str(job_id).rsplit("-", 1)[-1]) % len(self.clips)
        return {
            "id": job_id,
            "status": "completed",
            "result_url": self.clips[index].as_uri(),
            "job_type": "text2video_kling3_0",
        }


def _insert_tts_row(db_conn, variant_id: int, *, job_id: str = "tts-job-0") -> int:
    """
    A `text2speech_v2` row against this variant, shaped like `voices` writes it.

    Hand-built rather than driven through `generate_voiceover`, because the
    scenario needs the row to exist at a chosen point in the id order and the
    real function always appends. What keeps it honest is the CONSTANT: `model`
    comes from `voices.TTS_JOB_TYPE`, the same name the producer writes, and
    `test_audio_rights.py::test_a_voiceover_writes_a_generation_jobs_row_naming_the_voice`
    asserts the real call lands that exact value in that exact column. Rename
    the job type and both move together.
    """
    return db_conn.execute(
        "INSERT INTO generation_jobs "
        "(variant_id, provider, model, request_json, status, started_at) "
        "VALUES (%s, %s, %s, %s, 'completed', now()) RETURNING id",
        (
            variant_id,
            pipeline.PROVIDER,
            voices.TTS_JOB_TYPE,
            json.dumps(
                {
                    "job_type": voices.TTS_JOB_TYPE,
                    "prompt": "Deal, meld, knock.",
                    "audio_rights": "generated",
                    pipeline.PROVIDER_JOB_ID_KEY: job_id,
                    "cost": {"credits": "3", "amount_usd": "0.1000"},
                }
            ),
        ),
    ).fetchone()[0]


def test_a_voiceover_row_never_stands_in_for_a_clip_on_RESUME(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """
    T-03-23 / WR-11. A variant's `generation_jobs` rows are not all the same
    KIND of job, and the resume matched them to prompts POSITIONALLY.

    `_existing_jobs` selected every row for the variant `ORDER BY id` with no
    filter on `model`, and `voices.generate_voiceover` writes a
    `text2speech_v2` row against the same `variant_id`. So a variant carrying a
    voiceover lined three clip prompts up against four rows and hit the
    fail-closed `len(existing) > len(prompts)` refusal -- a paid-for, perfectly
    resumable variant declared unreconcilable.

    Latent when it was found: nothing in production wires `generate_voiceover`
    yet. It arms the moment Phase 5 closes that stub, which is next, and by
    then the symptom is a stuck variant nobody can explain.

    Driven end to end with a FRESH port so "nothing was resubmitted" is
    observed at the seam rather than inferred from a row count.
    """
    first = run_video(db_conn, asset_and_item[1], VideoPort(clip_files), tmp_path)
    variant_id = first["variant_id"]

    tts_job_id = _insert_tts_row(db_conn, variant_id)

    # The premise: four rows, three prompts. Without the model filter this is
    # the fail-closed refusal.
    assert len(pipeline._existing_jobs(db_conn, variant_id)) == len(CLIP_PROMPTS) + 1

    context = pipeline.resume_context(db_conn, variant_id)
    resume_port = ResumingVideoPort(clip_files)
    resumed = pipeline.generate_variant(
        db_conn,
        resume_variant_id=variant_id,
        classifier=passing_classifier,
        sandbox_personas=NO_SANDBOX_PANEL,
        brand_kit=BrandKit(palette={"headline": "#FFFFFF", "cta": "#F5C542"}),
        port=resume_port,
        work_dir=tmp_path / "resume",
        poll_interval_s=0,
        **context,
    )

    assert resume_port.calls.count("submit") == 0, (
        "a resume must not re-submit a clip that is already paid for"
    )
    assert resumed["generation_job_ids"] == first["generation_job_ids"]
    assert tts_job_id not in resumed["generation_job_ids"], (
        "the TTS row is not a clip and must never be reported as one"
    )


def test_the_resume_match_refuses_to_line_a_prompt_up_against_a_TTS_row(
    asset_and_item, db_conn
):
    """
    The SILENT half, which is the one that costs bytes rather than an exception.

    The refusal above only fires when the extra row pushes the count past the
    prompt count. Crash after two of three clips with a voiceover already
    recorded and you get three rows for three prompts -- so nothing trips, and
    prompt 0 resumes against the TTS job: an unsubmitted clip is treated as
    done and an audio URL is downloaded as a video clip. Under the old query the
    row at index 0 IS the TTS row, because it has the lowest id.

    Built by hand at the row level, because reaching this state through
    `generate_variant` means crashing it mid-loop and the thing under test is
    the query, not the crash.
    """
    item_id = asset_and_item[1]
    variant_id = db_conn.execute(
        "INSERT INTO content_variants (content_item_id, label) "
        "VALUES (%s, 'v-mixed') RETURNING id",
        (item_id,),
    ).fetchone()[0]

    # Voiceover FIRST -- the natural order, and the one that puts the TTS row at
    # the lowest id where positional matching maps it to clip 0.
    tts_job_id = _insert_tts_row(db_conn, variant_id)
    clip_job_ids = [
        db_conn.execute(
            "INSERT INTO generation_jobs "
            "(variant_id, provider, model, request_json, status, started_at) "
            "VALUES (%s, %s, 'text2video_kling3_0', %s, 'completed', now()) "
            "RETURNING id",
            (
                variant_id,
                pipeline.PROVIDER,
                json.dumps(
                    {
                        pipeline.PROVIDER_JOB_ID_KEY: f"clip-{index}",
                        "cost": {"credits": "8"},
                    }
                ),
            ),
        ).fetchone()[0]
        for index in range(2)
    ]

    unfiltered = [job["id"] for job in pipeline._existing_jobs(db_conn, variant_id)]
    assert unfiltered == [tts_job_id, *clip_job_ids], (
        "the premise: three rows for what is a two-clip resume, TTS first"
    )

    filtered = pipeline._existing_jobs(
        db_conn, variant_id, model="text2video_kling3_0"
    )
    assert [job["id"] for job in filtered] == clip_job_ids
    assert filtered[0][pipeline.PROVIDER_JOB_ID_KEY] == "clip-0", (
        "clip 0 must resume against clip 0's provider handle, not against the "
        "voiceover's -- polling that handle downloads an mp3 as a video clip"
    )


def test_the_replay_record_is_found_even_when_a_TTS_row_owns_the_lowest_id(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """
    `resume_context` is the one caller that legitimately reads every row -- it
    is recovering `job_type`, so it cannot filter on it -- and it took
    `jobs[0]`. A voiceover generated before the clips owns the lowest id, and
    that row carries no replay record, so a resumable variant reported itself as
    predating stage-tick resume and got parked as unreconcilable.

    The fix looks for the KEY rather than trusting position. The refusal keeps
    its force: no row carrying one is still a hard LookupError, asserted below,
    never a reconstructed guess.
    """
    result = run_video(db_conn, asset_and_item[1], VideoPort(clip_files), tmp_path)

    # The replay record, taken VERBATIM off a real run rather than written out
    # here. A hand-typed context would test this function against a shape only
    # this test believes in, which is the failure the coverage test at the
    # bottom of `test_generation_stage.py` exists to prevent.
    real_request = db_conn.execute(
        "SELECT request_json FROM generation_jobs WHERE variant_id = %s "
        "ORDER BY id LIMIT 1",
        (result["variant_id"],),
    ).fetchone()[0]
    if not isinstance(real_request, dict):
        real_request = json.loads(real_request)
    assert pipeline.VARIANT_CONTEXT_KEY in real_request

    # `id` is GENERATED ALWAYS, so the order is fixed at insert time: a second
    # variant, voiceover row first, then the clip row carrying the real record.
    other_variant = db_conn.execute(
        "INSERT INTO content_variants (content_item_id, label) "
        "VALUES (%s, 'v-vo-first') RETURNING id",
        (asset_and_item[1],),
    ).fetchone()[0]
    tts_job_id = _insert_tts_row(db_conn, other_variant, job_id="tts-job-9")
    db_conn.execute(
        "INSERT INTO generation_jobs "
        "(variant_id, provider, model, request_json, status, started_at) "
        "VALUES (%s, %s, 'text2video_kling3_0', %s, 'completed', now())",
        (other_variant, pipeline.PROVIDER, json.dumps(real_request)),
    )

    rows = pipeline._existing_jobs(db_conn, other_variant)
    assert rows[0]["id"] == tts_job_id, (
        "the premise: the TTS row is the oldest, so `jobs[0]` is not a clip"
    )
    assert not rows[0]["request"].get(pipeline.VARIANT_CONTEXT_KEY)

    context = pipeline.resume_context(db_conn, other_variant)
    assert context["job_type"] == "text2video_kling3_0"
    assert list(context["clip_prompts"]) == list(CLIP_PROMPTS)

    # And the refusal still refuses: strip every replay record and it raises.
    db_conn.execute(
        "UPDATE generation_jobs SET request_json = request_json - %s "
        "WHERE variant_id = %s",
        (pipeline.VARIANT_CONTEXT_KEY, other_variant),
    )
    with pytest.raises(LookupError):
        pipeline.resume_context(db_conn, other_variant)


def test_one_generation_per_shot_not_one_reused_clip(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """
    Three prompts must cost three generations.

    A lane that submitted once and repeated the clip would produce a plausible
    18-second cut for a third of the credits and a third of the content -- and
    nothing else in this file would notice.
    """
    port = VideoPort(clip_files)
    result = run_video(db_conn, asset_and_item[1], port, tmp_path)

    assert port.calls.count("submit") == len(CLIP_PROMPTS)
    assert len(result["generation_job_ids"]) == len(CLIP_PROMPTS)
    assert len(set(result["job_ids"])) == len(CLIP_PROMPTS)

    rows = db_conn.execute(
        "SELECT count(*) FROM generation_jobs WHERE variant_id = %s",
        (result["variant_id"],),
    ).fetchone()[0]
    assert rows == len(CLIP_PROMPTS)


# ---------------------------------------------------------------------------
# 2. THE CALL ORDER, observed at the seams
# ---------------------------------------------------------------------------


def test_the_call_order_across_the_seams(
    asset_and_item, db_conn, clip_files, tmp_path, monkeypatch
):
    """
    submit/poll xN -> assemble -> gates -> c2pa -> verify, and nothing after.

    Observed by wrapping the real functions rather than inferred from the
    output, because the output is satisfied by several wrong orders -- notably
    the one that signs before assembling, which produces an identical-looking
    mp4 carrying no manifest at all.
    """
    order: list[str] = []

    real_assemble = assembly.assemble
    real_run_gates = qa_gates.run_gates
    real_embed = c2pa_embed.embed_manifest
    real_verify = c2pa_embed.verify_manifest

    def spy_assemble(*a, **kw):
        order.append("assemble")
        return real_assemble(*a, **kw)

    def spy_gates(*a, **kw):
        order.append("gates")
        return real_run_gates(*a, **kw)

    def spy_embed(*a, **kw):
        order.append("c2pa")
        return real_embed(*a, **kw)

    def spy_verify(*a, **kw):
        order.append("verify")
        return real_verify(*a, **kw)

    monkeypatch.setattr(assembly, "assemble", spy_assemble)
    monkeypatch.setattr(pipeline.assembly, "assemble", spy_assemble)
    monkeypatch.setattr(qa_gates, "run_gates", spy_gates)
    monkeypatch.setattr(c2pa_embed, "embed_manifest", spy_embed)
    monkeypatch.setattr(pipeline.c2pa_embed, "embed_manifest", spy_embed)
    monkeypatch.setattr(c2pa_embed, "verify_manifest", spy_verify)

    class OrderedPort(VideoPort):
        def submit(self, request):
            order.append("submit")
            return super().submit(request)

        def poll(self, job_id):
            order.append("poll")
            return super().poll(job_id)

    port = OrderedPort(clip_files)

    result = pipeline.generate_variant(
        db_conn,
        content_item_id=asset_and_item[1],
        kind="video",
        job_type="text2video_kling3_0",
        scene_prompt=SCENE,
        clip_prompts=CLIP_PROMPTS,
        hook_clip_index=1,
        caption_lines=CAPTION_LINES,
        brand_kit=BrandKit(palette={"headline": "#FFFFFF"}),
        headline="Deal yourself in",
        cta="Play free today",
        classifier=passing_classifier,
        sandbox_personas=NO_SANDBOX_PANEL,
        port=port,
        work_dir=tmp_path / "work",
        poll_interval_s=0,
    )

    # Every clip is submitted AND polled before anything is assembled.
    assert order[: 2 * len(CLIP_PROMPTS)] == ["submit", "poll"] * len(CLIP_PROMPTS)

    tail = order[2 * len(CLIP_PROMPTS) :]
    # `verify` appears twice: `embed_manifest` reads its own output back in the
    # same process (03-RESEARCH Pitfall 4), which is the read that proves the
    # bytes recorded for publish still carry the manifest.
    assert tail[0] == "assemble"
    assert tail[1] == "gates"
    assert tail[2] == "c2pa"
    assert "verify" in tail[3:]
    # C2PA is the LAST thing that touches these bytes. There is no upload seam
    # here any more (CR-01): the signed file is recorded by path and the publish
    # path uploads it after approval, so the tail ends at the signature.
    assert tail[-1] == "verify"
    assert pathlib.Path(result["asset_path"]).is_file()

    assert order.index("assemble") < order.index("c2pa"), (
        "C2PA must come after every ffmpeg encode. Signing first leaves "
        "ManifestNotFound on the published bytes while every call still "
        "returns success (measured, test_qa_gates_spec.py)."
    )


def test_the_recorded_bytes_carry_a_verifiable_manifest(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """
    The end state the ordering exists to protect, asserted on the file itself.

    The order test can be satisfied by calls in the right sequence over the
    wrong file. This reads the manifest back off exactly the path stored in
    `content_variants.asset_path` -- the value the publish path will hand to
    `upload_asset`, not an intermediate the test happens to know about.
    """
    port = VideoPort(clip_files)
    result = run_video(db_conn, asset_and_item[1], port, tmp_path)

    recorded = db_conn.execute(
        "SELECT asset_path FROM content_variants WHERE id = %s",
        (result["variant_id"],),
    ).fetchone()[0]
    read_back = c2pa_embed.verify_manifest(pathlib.Path(recorded))
    assert read_back["validation_state"] == "Valid"
    assert read_back["digital_source_type"] == (
        c2pa_embed.COMPOSITE_WITH_TRAINED_ALGORITHMIC_MEDIA
    )
    # The [M] boundary survives the lane change.
    assert read_back["platform_recognised_disclosure"] is None


def test_the_signed_video_keeps_its_container_suffix(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """
    `c2pa` picks its container binding from the extension.

    Signing an mp4 into a path ending `.jpg` -- which the image lane's hardcoded
    suffix would have done -- asks it to write a JPEG manifest over BMFF bytes.
    """
    port = VideoPort(clip_files)
    result = run_video(db_conn, asset_and_item[1], port, tmp_path)
    assert result["asset_path"].endswith(".mp4")


# ---------------------------------------------------------------------------
# 3. REQ-025 and REQ-009 do not get weaker because there are now N prompts
# ---------------------------------------------------------------------------


def test_every_clip_prompt_goes_through_the_req_025_builder(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """
    A shot list is N chances to smuggle a text-render instruction, not one.

    Building the first prompt through the gate and the rest around it is exactly
    the bypass `test_no_text_render_bypass.py` exists to make impossible, and it
    is the natural mistake when a loop replaces a single call.
    """
    from generation.briefs import GenerationBriefRefused

    port = VideoPort(clip_files)
    with pytest.raises(GenerationBriefRefused) as excinfo:
        run_video(
            db_conn,
            asset_and_item[1],
            port,
            tmp_path,
            clip_prompts=(
                CLIP_PROMPTS[0],
                CLIP_PROMPTS[1],
                "a closing shot with a banner reading Play Gin Rummy Super",
            ),
        )
    assert excinfo.value.marker == "banner reading"
    # Refused BEFORE any spend: the builder runs over the whole shot list before
    # the first submit, so a bad third prompt does not cost two generations.
    assert port.calls.count("submit") == 0


def test_a_one_clip_video_plan_is_refused(asset_and_item, db_conn, clip_files, tmp_path):
    port = VideoPort(clip_files)
    with pytest.raises(ValueError) as excinfo:
        run_video(db_conn, asset_and_item[1], port, tmp_path, clip_prompts=None)
    assert "clip_prompts" in str(excinfo.value)
    assert port.calls == []


def test_a_ledger_row_is_written_before_each_clips_platform_call(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """
    REQ-009 per clip, observed AT CALL TIME.

    Counting rows afterwards is satisfied by a pipeline that writes them all at
    the end -- which is precisely the version that loses the accounting for the
    call that crashed. So the ledger is counted from inside `submit`.
    """
    asset_id, item_id = asset_and_item
    observed: list[int] = []

    class LedgerWatchingPort(VideoPort):
        def submit(self, request):
            rows = db_conn.execute(
                "SELECT count(*) FROM cost_ledger WHERE asset_id = %s "
                "AND category = 'generation'",
                (asset_id,),
            ).fetchone()[0]
            observed.append(rows)
            return super().submit(request)

    port = LedgerWatchingPort(clip_files)
    result = run_video(db_conn, item_id, port, tmp_path)

    # One row already present at the first submit, two at the second, three at
    # the third -- each written BEFORE its own call.
    assert observed == [1, 2, 3]

    total = db_conn.execute(
        "SELECT sum(amount_usd) FROM cost_ledger WHERE asset_id = %s "
        "AND category = 'generation'",
        (asset_id,),
    ).fetchone()[0]
    assert Decimal(str(total)) == result["cost_usd"]


def test_each_clips_job_row_records_its_own_cost_not_the_variant_total(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """
    Stamping the total on each of three rows triples the apparent spend to
    anyone summing `generation_jobs.cost_usd` -- which is the column 03-06's
    pricing review will sum.
    """
    port = VideoPort(clip_files)
    result = run_video(db_conn, asset_and_item[1], port, tmp_path)

    costs = [
        r[0]
        for r in db_conn.execute(
            "SELECT cost_usd FROM generation_jobs WHERE variant_id = %s ORDER BY id",
            (result["variant_id"],),
        ).fetchall()
    ]
    assert len(costs) == 3
    assert sum(Decimal(str(c)) for c in costs) == result["cost_usd"]
    assert all(Decimal(str(c)) < result["cost_usd"] for c in costs)


def test_raw_credits_survive_verbatim_on_every_clip_row(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """The rate stays reversible on the video lane too (03-01's open question)."""
    port = VideoPort(clip_files)
    result = run_video(db_conn, asset_and_item[1], port, tmp_path)

    rows = db_conn.execute(
        "SELECT request_json FROM generation_jobs WHERE variant_id = %s ORDER BY id",
        (result["variant_id"],),
    ).fetchall()
    for index, (request_json,) in enumerate(rows):
        payload = request_json if isinstance(request_json, dict) else json.loads(request_json)
        assert payload["cost"]["rate_ratified"] is False
        assert Decimal(payload["cost"]["credits"]) == Decimal("8")
        assert payload["cost"]["clip_index"] == index


# ---------------------------------------------------------------------------
# 4. The gates, and the audio rights, on the wired lane
# ---------------------------------------------------------------------------


def test_the_spec_gate_verdict_in_qa_json_is_the_video_verdict(
    asset_and_item, db_conn, clip_files, tmp_path
):
    port = VideoPort(clip_files)
    result = run_video(db_conn, asset_and_item[1], port, tmp_path)

    assert result["qa_json"]["spec"]["kind"] == "video"
    assert result["qa_json"]["spec"]["width"] == 1080
    assert set(qa_gates.GATE_ORDER) <= set(result["qa_json"])


def test_a_failing_gate_leaves_the_video_variant_unselected(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """REQ-018's edge case, on the video lane: any gate failing means not selected."""

    def unsafe(image_path, *, schema, prompt, **kwargs):
        if schema is VisionQAResult:
            return VisionQAResult(
                garbled_text=True,
                visible_artifacts=False,
                warped_logo=False,
                brand_color_match=True,
                aesthetic_score=9,
            )
        return SafetyResult(
            contains_minor=False, nsfw=False, gambling_positioning_violation=False
        )

    port = VideoPort(clip_files)
    result = run_video(db_conn, asset_and_item[1], port, tmp_path, classifier=unsafe)

    assert result["qa_json"]["vision_qa"]["passed"] is False
    assert result["is_selected"] is False

    selected = db_conn.execute(
        "SELECT is_selected FROM content_variants WHERE id = %s",
        (result["variant_id"],),
    ).fetchone()[0]
    assert selected is False


def test_the_wired_lane_defaults_to_silent_audio_and_records_it(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """
    REQ-026: the default is the honest fallback, not an unset field.

    A silent cut with burned captions is a legitimate publishable variant. What
    must never happen is a lane that reaches an encoder with an audio source
    nobody chose.
    """
    port = VideoPort(clip_files)
    result = run_video(db_conn, asset_and_item[1], port, tmp_path)

    streams = {
        s["codec_type"]: s
        for s in assembly.probe(pathlib.Path(result["asset_path"]))["streams"]
    }
    assert streams["audio"]["codec_name"] == "aac"


def test_an_uncontrolled_audio_source_never_reaches_an_encoder(
    asset_and_item, db_conn, clip_files, tmp_path
):
    port = VideoPort(clip_files)
    with pytest.raises(assembly.AudioRightsRefused):
        run_video(
            db_conn,
            asset_and_item[1],
            port,
            tmp_path,
            audio_source="tiktok_music:7284719",
            audio_path=tmp_path / "borrowed.m4a",
        )


# ---------------------------------------------------------------------------
# 5. The image lane is untouched
# ---------------------------------------------------------------------------


def test_the_image_lane_still_composites_and_never_assembles(
    asset_and_item, db_conn, tmp_path, monkeypatch
):
    """
    The video lane must not have become a branch the image lane also walks.

    `generate_variant` grew a `kind` parameter; the risk of that change is a
    shared code path that now calls ffmpeg for a JPEG. Asserted by making
    `assemble` explode.
    """
    from PIL import Image

    def must_not_assemble(*a, **kw):
        raise AssertionError("the image lane called assembly.assemble")

    monkeypatch.setattr(pipeline.assembly, "assemble", must_not_assemble)

    composited: list[str] = []
    real_composite = compositing.composite_image

    def spy(*a, **kw):
        composited.append("composite")
        return real_composite(*a, **kw)

    monkeypatch.setattr(pipeline.compositing, "composite_image", spy)

    image = tmp_path / "generated.png"
    Image.new("RGB", (1536, 1536), (54, 44, 32)).save(image)

    class ImagePort(VideoPort):
        def poll(self, job_id):
            self.calls.append("poll")
            return {
                "id": job_id,
                "status": "completed",
                "result_url": image.as_uri(),
                "job_type": "text2image_soul_v2",
            }

    port = ImagePort([image])
    result = pipeline.generate_variant(
        db_conn,
        content_item_id=asset_and_item[1],
        job_type="text2image_soul_v2",
        scene_prompt=SCENE,
        brand_kit=BrandKit(palette={"headline": "#FFFFFF", "cta": "#F5C542"}),
        headline="Deal yourself in",
        cta="Play free today",
        classifier=passing_classifier,
        sandbox_personas=NO_SANDBOX_PANEL,
        port=port,
        work_dir=tmp_path / "work",
        poll_interval_s=0,
    )

    assert composited == ["composite"]
    assert result["kind"] == "image"
    assert result["duration_s"] is None
    assert result["cover_path"] is None
    assert result["asset_path"].endswith(".jpg")

    # And NULL on the row, not the empty string. Only the video lane has a
    # cover; a value that looks like a path and is not is worse than no value.
    assert (
        db_conn.execute(
            "SELECT cover_path FROM content_variants WHERE id = %s",
            (result["variant_id"],),
        ).fetchone()[0]
        is None
    )


# ---------------------------------------------------------------------------
# The cover frame reaches a durable row (03-VERIFICATION, criterion 5)
# ---------------------------------------------------------------------------


def test_the_cover_frame_is_persisted_on_the_variant_row(
    asset_and_item, db_conn, clip_files, tmp_path
):
    """
    ROADMAP criterion 5 asks for a SELECTED cover frame. Extraction alone is
    not selection.

    Before migration 009 this lane cut a real frame at the plan's timestamp,
    returned its path in `generate_variant`'s dict, and dropped it: no column
    held it, the generation stage never read it, and the file died with the
    work directory. Every other assertion in this file stayed green throughout
    -- which is exactly why the gap survived a code review and a security
    audit and was only found by verification.

    So this asserts the DURABLE fact, read back out of the database rather than
    off the return value. A `generate_variant` that returned a plausible
    `cover_path` and persisted nothing fails here and nowhere else.
    """
    port = VideoPort(clip_files)
    result = run_video(db_conn, asset_and_item[1], port, tmp_path)

    recorded_asset, recorded_cover = db_conn.execute(
        "SELECT asset_path, cover_path FROM content_variants WHERE id = %s",
        (result["variant_id"],),
    ).fetchone()

    assert recorded_cover is not None, (
        "the cover frame was extracted and then dropped -- criterion 5's "
        "'selected cover frame' has nothing to select"
    )
    assert recorded_cover == result["cover_path"]

    # It is the FRAME, not the cut. A row that stored the video path in the
    # cover column would satisfy "not None" and be useless.
    assert recorded_cover != recorded_asset
    assert pathlib.Path(recorded_cover).suffix == ".jpg"
    assert pathlib.Path(recorded_asset).suffix == ".mp4"

    # A LOCAL FILE PATH, `asset_path`'s contract: still on this machine when
    # the row is read back, which is the property the publish path depends on.
    cover = pathlib.Path(recorded_cover)
    assert cover.is_file()
    assert cover.read_bytes()[:2] == b"\xff\xd8", "not JPEG bytes"

    # And it is honest about being unsigned: the frame is cut from the
    # assembled video BEFORE the C2PA embed, so it carries no manifest. A
    # future consumer reading this column must not present it as signed.
    with pytest.raises(c2pa_embed.ManifestMissing):
        c2pa_embed.verify_manifest(cover)


# ---------------------------------------------------------------------------
# The D-69 block branch, driven END TO END for the first time
# ---------------------------------------------------------------------------
#
# The unit half (`blocks_publication`'s truth table) lives in
# `test_sandbox_pipeline.py`. This drives the branch through the REAL
# `generate_variant`, because the branch's first defect was invisible to every
# unit test: the block's event line called `log_event` without an import, so
# the first unanimous video reject in production would have raised NameError
# AFTER the credits were spent and BEFORE the variant write -- leaving the job
# rows 'running' and `pending_variants` re-running the gates plus the whole
# panel on every tick, forever. A branch nothing ever executes is where that
# class of defect lives.


def test_a_unanimous_panel_reject_blocks_the_video_end_to_end(
    asset_and_item, db_conn, clip_files, tmp_path, monkeypatch
):
    # The mechanism, kept for a calibrated panel; shipped empty since
    # 2026-10-06 (operator: "panel advisory only").
    import sandbox.gates as _sg

    monkeypatch.setattr(_sg, "BLOCKING_LANES", frozenset({"video"}))
    from sandbox import personas as personas_mod
    from sandbox.gates import SANDBOX_BLOCK_KEY, SANDBOX_KEY

    panel = (personas_mod.fixture_persona(),) * 3

    def rejecting_judge(rendered_path, *, prompt, schema, on_cost=None):
        return schema(
            verdict="reject",
            rank_score=0.05,
            reason="a constructed unanimous reject; no model was called",
        )

    port = VideoPort(clip_files)
    result = run_video(
        db_conn,
        asset_and_item[1],
        port,
        tmp_path,
        sandbox_personas=panel,
        sandbox_classifier=rejecting_judge,
    )

    # The block took selection away (D-69) and recorded itself under its own
    # key, beside -- never inside -- the five REQ-018 verdicts.
    assert result["is_selected"] is False
    block = result["qa_json"][SANDBOX_BLOCK_KEY]
    assert block["blocked"] is True
    assert block["lane"] == "video"
    assert block["n_reject"] == block["n_personas"] == 3
    assert result["qa_json"][SANDBOX_KEY]["verdict"] == "reject"

    # The variant write LANDED: the refusal is durable, the artifact recorded,
    # and the jobs reached their terminal state -- the exact facts the
    # NameError destroyed. A wedged variant here would have asset_path NULL
    # and jobs still 'running', re-entering `pending_variants` forever.
    asset_path, selected = db_conn.execute(
        "SELECT asset_path, is_selected FROM content_variants WHERE id = %s",
        (result["variant_id"],),
    ).fetchone()
    assert asset_path is not None
    assert selected is False
    statuses = {
        r[0]
        for r in db_conn.execute(
            "SELECT status FROM generation_jobs WHERE variant_id = %s",
            (result["variant_id"],),
        ).fetchall()
    }
    assert statuses == {"completed"}
    assert pipeline.pending_variants(db_conn, asset_and_item[0]) == []

    # And the forensic event exists -- through the GUARDED logger this time.
    events = db_conn.execute(
        "SELECT detail FROM events WHERE category = 'sandbox.blocked_publication'"
    ).fetchall()
    assert len(events) == 1
    detail = events[0][0] if isinstance(events[0][0], dict) else json.loads(events[0][0])
    assert detail["variant_id"] == result["variant_id"]
    assert detail["n_reject"] == 3


def test_a_logging_failure_on_the_block_path_cannot_wedge_the_variant(
    asset_and_item, db_conn, clip_files, tmp_path, monkeypatch
):
    import sandbox.gates as _sg

    monkeypatch.setattr(_sg, "BLOCKING_LANES", frozenset({"video"}))
    """
    The P0 regression itself, held structurally: whatever goes wrong INSIDE
    the block's forensic event -- an unimported name then, a dead pool at
    3am next -- the variant write after it must still land. Diagnostics must
    never change the outcome.
    """
    from sandbox import personas as personas_mod

    def exploding_log_event(conn, category, **detail):
        raise RuntimeError("the forensic pool is gone")

    import db.client as db_client

    monkeypatch.setattr(db_client, "log_event", exploding_log_event)

    def rejecting_judge(rendered_path, *, prompt, schema, on_cost=None):
        return schema(verdict="reject", rank_score=0.05, reason="constructed")

    port = VideoPort(clip_files)
    result = run_video(
        db_conn,
        asset_and_item[1],
        port,
        tmp_path,
        sandbox_personas=(personas_mod.fixture_persona(),),
        sandbox_classifier=rejecting_judge,
    )

    assert result["is_selected"] is False
    asset_path = db_conn.execute(
        "SELECT asset_path FROM content_variants WHERE id = %s",
        (result["variant_id"],),
    ).fetchone()[0]
    assert asset_path is not None, (
        "a logging failure aborted the variant write -- the block path is "
        "wedgeable again"
    )
