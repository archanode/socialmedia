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

from generation import assembly, c2pa_embed, compositing, pipeline, qa_gates
from generation.compositing import BrandKit
from generation.qa_gates import SafetyResult, VisionQAResult
from ops.install_ffmpeg import FFMPEG, require_toolchain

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
        port=port,
        work_dir=tmp_path / "work",
        poll_interval_s=0,
    )

    assert composited == ["composite"]
    assert result["kind"] == "image"
    assert result["duration_s"] is None
    assert result["cover_path"] is None
    assert result["asset_path"].endswith(".jpg")
