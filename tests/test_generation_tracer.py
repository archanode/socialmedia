"""
The Phase 3 tracer: one image, the whole pipeline, and the guards around it.

Two populations of test live here and they answer different questions.

The NON-SLOW tests pin behaviour that no live call could demonstrate reliably:
the credential watch firing when the wrapped call RAISED (you cannot ask a
vendor CLI to crash inside its token-rotation window on demand), the gate engine
short-circuiting, `is_selected` staying false when a gate fails. These use fakes
whose response shapes come from `tests/fixtures/generation/` -- verbatim live
envelopes -- rather than from imagination.

The SLOW test is the tracer proper. It spends ~0.12 credits and a few cents of
Haiku to prove the architecture end to end on real infrastructure. Everything
above it can be true while the whole thing still does not work; that test is the
only one that can say otherwise.
"""

from __future__ import annotations

import json
import pathlib
import types
from decimal import Decimal

import pytest
from PIL import Image

from generation import higgsfield_cli, pipeline, qa_gates
from generation.briefs import GenerationBriefRefused, build_generation_brief
from generation.compositing import BrandKit, composite_image
from generation.higgsfield_cli import (
    CredentialsTorn,
    HiggsfieldCLIError,
    call_with_credential_watch,
)
from generation.qa_gates import SafetyResult, VisionQAResult, all_passed, run_gates
from tests.conftest import NO_SANDBOX_PANEL

FIXTURES = pathlib.Path(__file__).parent / "fixtures" / "generation"

#: A neutral, compliant scene. No text request (REQ-025), no people at all --
#: which sidesteps `config/assets/ginrummysuper.yaml`'s hard 18+ floor rather
#: than relying on the safety gate to adjudicate it -- and no luck iconography,
#: no casino furniture, no currency (the `gambling_positioning` bans).
TRACER_PROMPT = (
    "an autumn card table still life, worn wooden table, warm afternoon light "
    "through a window, a fanned deck of playing cards face down, a cup of tea, "
    "amber and forest-green palette, soft depth of field, no people"
)


def fixture_kit() -> BrandKit:
    return BrandKit(
        logo_path=FIXTURES / "fixture_logo.png",
        font_path=None,  # Pillow's bundled open-licensed default; see BrandKit
        palette={"headline": "#FFFFFF", "cta": "#F5C542", "brand": "#1C4A34"},
    )


def load_fixture(name: str):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# REQ-025: the builder refuses
# ---------------------------------------------------------------------------


def test_brief_refuses_a_text_render_instruction():
    with pytest.raises(GenerationBriefRefused) as excinfo:
        build_generation_brief(
            "text2image_soul_v2",
            "a card table with a banner reading Play Gin Rummy Super",
        )
    assert excinfo.value.marker == "banner reading"


def test_brief_accepts_a_clean_scene_prompt():
    brief = build_generation_brief(
        "text2image_soul_v2", TRACER_PROMPT, aspect_ratio="1:1"
    )
    assert brief["job_type"] == "text2image_soul_v2"
    assert brief["prompt"] == TRACER_PROMPT
    assert brief["aspect_ratio"] == "1:1"


# ---------------------------------------------------------------------------
# The credential watch. The finally-block contract is the whole point.
# ---------------------------------------------------------------------------


@pytest.fixture()
def fake_credentials(tmp_path, monkeypatch):
    """
    Point the watch at a credential file this test owns.

    Never the real `C:\\Users\\dangh\\.config\\higgsfield\\credentials.json`. A
    test that writes there could destroy the operator's live session, and one
    that merely reads it would still be asserting against a file the CLI
    rewrites underneath it.
    """
    path = tmp_path / "credentials.json"

    def write(access: str = "access-1", refresh: str = "refresh-1") -> None:
        path.write_text(
            json.dumps(
                {
                    "access_token": access,
                    "refresh_token": refresh,
                    "expires_at": 1788471863,
                    "token_type": "Bearer",
                }
            ),
            encoding="utf-8",
        )

    write()
    monkeypatch.setattr(higgsfield_cli, "CRED_PATH", path)
    return types.SimpleNamespace(path=path, write=write)


class RecordingConn:
    """Captures `log_event` calls without a database."""

    def __init__(self) -> None:
        self.events: list[tuple[str, dict]] = []


@pytest.fixture()
def captured_events(monkeypatch):
    events: list[tuple[str, dict]] = []
    monkeypatch.setattr(
        higgsfield_cli,
        "_log",
        lambda conn, category, **detail: events.append((category, detail)),
    )
    return events


def test_watch_detects_rotation_on_a_call_that_SUCCEEDED(
    fake_credentials, captured_events
):
    def rotate_and_succeed():
        fake_credentials.write(access="access-2", refresh="refresh-2")
        return "ok"

    result = call_with_credential_watch(
        rotate_and_succeed, conn=RecordingConn(), context="unit"
    )
    assert result == "ok"
    assert [c for c, _ in captured_events] == ["higgsfield.credential_rotated"]


def test_watch_detects_rotation_when_the_call_ALSO_RAISED(
    fake_credentials, captured_events
):
    """
    The amendment to 03-RESEARCH Pattern 2, pinned by a test.

    Pattern 2's example takes the after-snapshot on the straight-line success
    path, so it observes nothing in the case it exists for. A crash inside the
    CLI's rotation window is exactly the event most likely to ALSO exit
    nonzero -- the two failures are correlated, not independent -- so a watch
    that only inspects successful calls is decorative precisely where it should
    be earning its place.

    Delete the `finally` in `call_with_credential_watch` and this test goes red.
    """

    def rotate_then_fail():
        fake_credentials.write(access="access-2", refresh="refresh-2")
        raise HiggsfieldCLIError("hf.exe generate create failed (rc=1)")

    with pytest.raises(HiggsfieldCLIError):
        call_with_credential_watch(
            rotate_then_fail, conn=RecordingConn(), context="unit"
        )

    assert [c for c, _ in captured_events] == ["higgsfield.credential_rotated"]
    _, detail = captured_events[0]
    assert detail["call_raised"] == "HiggsfieldCLIError", (
        "the event must record that the wrapped call failed -- a rotation "
        "logged identically whether the call succeeded or crashed loses the "
        "distinction an operator needs"
    )


def test_watch_logs_fingerprints_only_never_raw_tokens(
    fake_credentials, captured_events
):
    def rotate():
        fake_credentials.write(access="super-secret-access", refresh="super-secret-refresh")

    call_with_credential_watch(rotate, conn=RecordingConn(), context="unit")
    blob = json.dumps(captured_events, default=str)
    assert "super-secret-access" not in blob
    assert "super-secret-refresh" not in blob
    assert "access-1" not in blob
    _, detail = captured_events[0]
    assert len(detail["after"]["access_fp"]) == 16


def test_watch_raises_on_a_torn_file_after_a_SUCCESSFUL_call(fake_credentials):
    def tear_it():
        fake_credentials.path.write_text('{"access_token": "half-writ', encoding="utf-8")
        return "ok"

    with pytest.raises(CredentialsTorn):
        call_with_credential_watch(tear_it, context="unit")


def test_torn_file_after_a_FAILED_call_chains_the_original_error(fake_credentials):
    """
    Both facts survive. The CLI's own failure is the CAUSE; losing it to report
    only the symptom would hand an operator the less useful half at 3am.
    """
    original = HiggsfieldCLIError("hf.exe generate create failed (rc=1)")

    def tear_and_fail():
        fake_credentials.path.write_text('{"access_token": "half-writ', encoding="utf-8")
        raise original

    with pytest.raises(CredentialsTorn) as excinfo:
        call_with_credential_watch(tear_and_fail, context="unit")
    assert excinfo.value.__cause__ is original


def test_watch_is_silent_when_nothing_changed(fake_credentials, captured_events):
    call_with_credential_watch(lambda: "ok", conn=RecordingConn(), context="unit")
    assert captured_events == []


# ---------------------------------------------------------------------------
# The measured envelopes -- and the submit shape that would have been guessed
# ---------------------------------------------------------------------------


def test_submit_envelope_is_an_array_of_bare_id_strings():
    """
    Guard the fact that would otherwise be re-guessed by every future reader.

    03-RESEARCH's Pattern 1 example ends `return json.loads(result.stdout)
    # contains the job id to persist`, which reads as an object you index by
    key. The live CLI returns `["<uuid>"]`. Code written to the research would
    have raised `TypeError: list indices must be integers` on its first real
    call.
    """
    payload = load_fixture("submit_text2image_soul_v2.json")
    assert isinstance(payload, list)
    assert all(isinstance(item, str) for item in payload)
    assert higgsfield_cli._extract_job_ids(payload) == payload


def test_poll_envelope_is_an_object_with_a_result_url():
    record = load_fixture("poll_text2image_soul_v2_completed.json")
    assert isinstance(record, dict)
    assert record["status"] == "completed"
    assert record["result_url"].endswith(".png")
    assert record["status"] in higgsfield_cli.TERMINAL_STATUSES


def test_in_progress_poll_record_has_no_result_url():
    record = load_fixture("poll_text2image_soul_v2_in_progress.json")
    assert record["status"] == "in_progress"
    assert record["result_url"] is None
    assert record["status"] not in higgsfield_cli.TERMINAL_STATUSES, (
        "an unrecognised or non-terminal status must keep the poll loop "
        "running -- treating it as terminal would invent a failure the API "
        "never reported"
    )


def test_cost_envelope_carries_a_credits_key():
    assert set(load_fixture("cost_text2image_soul_v2.json")) == {"credits"}


# ---------------------------------------------------------------------------
# Compositing + gates, no network
# ---------------------------------------------------------------------------


@pytest.fixture()
def generated_background(tmp_path):
    """Stands in for the model's output: same size the live model returns."""
    path = tmp_path / "generated.png"
    Image.new("RGB", (1536, 1536), (54, 44, 32)).save(path)
    return path


def test_composite_produces_a_spec_passing_jpeg(generated_background, tmp_path):
    out = composite_image(
        generated_background,
        tmp_path / "composited.jpg",
        brand_kit=fixture_kit(),
        headline="Deal yourself in this autumn",
        cta="Free on the App Store",
    )
    with Image.open(out) as im:
        assert im.format == "JPEG"
        assert im.size == (1536, 1536)
    assert qa_gates._gate_spec(out).passed


def passing_classifier(image_path, *, prompt, schema):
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


def failing_safety_classifier(image_path, *, prompt, schema):
    if schema is VisionQAResult:
        return VisionQAResult(
            garbled_text=False,
            visible_artifacts=False,
            warped_logo=False,
            brand_color_match=True,
            aesthetic_score=9,
        )
    return SafetyResult(
        contains_minor=True, nsfw=False, gambling_positioning_violation=False
    )


@pytest.fixture()
def composited(generated_background, tmp_path):
    return composite_image(
        generated_background,
        tmp_path / "composited.jpg",
        brand_kit=fixture_kit(),
        headline="Deal yourself in this autumn",
        cta="Free on the App Store",
    )


def test_all_five_gates_record_a_verdict(composited):
    verdicts = run_gates(composited, classifier=passing_classifier)
    assert list(verdicts) == list(qa_gates.GATE_ORDER)
    assert all_passed(verdicts)


def test_contains_minor_fails_the_safety_gate_unconditionally(composited):
    verdicts = run_gates(composited, classifier=failing_safety_classifier)
    assert verdicts["safety"]["passed"] is False
    assert verdicts["safety"]["contains_minor"] is True
    assert not all_passed(verdicts)


def test_a_failing_cheap_gate_short_circuits_the_expensive_ones(tmp_path):
    """
    Cost discipline, asserted rather than assumed.

    A wrongly-sized image must not reach a model call. The classifier here
    raises if invoked, so "the expensive gates did not run" is proven by the
    test passing rather than by reading the code.
    """

    def must_not_be_called(*args, **kwargs):
        raise AssertionError(
            "an expensive model gate ran after a free gate had already failed"
        )

    wrong_size = tmp_path / "wrong.jpg"
    Image.new("RGB", (800, 600), (10, 10, 10)).save(wrong_size, quality=90)

    verdicts = run_gates(wrong_size, classifier=must_not_be_called)
    assert verdicts["spec"]["passed"] is False
    for expensive in ("vision_qa", "aesthetic", "safety"):
        assert verdicts[expensive]["skipped"] is True
        assert verdicts[expensive]["passed"] is False
    assert not all_passed(verdicts)


def test_a_skipped_gate_is_not_a_pass():
    """`all_passed` must treat absence and skipping as failure, not as silence."""
    assert not all_passed({})
    assert not all_passed({name: {"passed": True} for name in qa_gates.GATE_ORDER[:3]})
    assert not all_passed(
        {name: {"passed": True, "skipped": True} for name in qa_gates.GATE_ORDER}
    )
    assert all_passed({name: {"passed": True} for name in qa_gates.GATE_ORDER})


def test_the_video_spec_branch_blocks_an_unreadable_cut_rather_than_reporting_green(
    tmp_path,
):
    """
    A video silently satisfying an IMAGE spec check is a gate that reports green
    while checking nothing -- worse than no gate, because it is believed.

    03-01 wrote this as `pytest.raises(ToolUnavailable)` because ffprobe was not
    installed and 03-05 was named as the plan that would install it. It now IS
    installed, so the same file exercises the real branch: ffprobe runs, cannot
    parse the bytes, and the gate returns a FAILED verdict.

    The distinction the rewrite preserves is the one that matters. "We could not
    check" (`ToolUnavailable`, still raised when ffprobe is absent -- see
    `tests/test_qa_gates_spec.py`) and "we checked and it is broken" are
    different answers, and collapsing them is how a gate starts passing things.
    """
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"not really a video")

    verdict = qa_gates._gate_spec(clip)
    assert verdict.passed is False
    assert verdict.detail["kind"] == "video"
    assert any("unreadable by ffprobe" in v for v in verdict.detail["violations"])


# ---------------------------------------------------------------------------
# THE LIVE TRACER
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_live_tracer_one_image_end_to_end(clean_b5_tables, tmp_path):
    """
    ~0.12 credits and a few cents of Haiku, spent to prove the architecture.

    Everything above this line can be green while the whole thing still does not
    work. This is the only test that can say otherwise, which is why it runs
    against the live CLI, live Haiku and the live database rather than fakes.

    Nothing is uploaded. Generation records a local signed FILE in
    `content_variants.asset_path` and the publish path uploads it after approval
    (CR-01), so a suite run leaves no public object in the brand's bucket. What
    IS asserted is that the bytes named by that column carry a verifiable
    manifest -- which is the property the ordering rule exists to produce.
    """
    from db.client import get_conn

    from generation.c2pa_embed import verify_manifest
    from generation.higgsfield_cli import HiggsfieldCLI, health_check

    print("\nhf.exe:", health_check())

    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('tracer-asset', 'Tracer Asset', 'mobile gaming', 'active') "
        "RETURNING id"
    ).fetchone()[0]
    content_item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image_post', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]

    # Record the envelopes the run actually observes, so the fixtures 03-02's
    # fake is built against stay honest rather than becoming a snapshot of one
    # historical day. `in_progress` in particular can only be caught here.
    seen: list[dict] = []

    def capture(record: dict) -> None:
        seen.append(record)
        status = record.get("status")
        if status and status not in higgsfield_cli.TERMINAL_STATUSES:
            # One fixture per distinct NON-TERMINAL status. The first live run
            # saw only `in_progress`; the second also saw `queued`, which no
            # amount of reading the CLI's help text would have revealed. Any
            # future status this pipeline encounters lands on disk the first
            # time it happens, rather than being noticed by whoever debugs the
            # poll loop later.
            target = FIXTURES / f"poll_text2image_soul_v2_{status}.json"
            target.write_text(json.dumps(record, indent=2), encoding="utf-8")

    result = pipeline.generate_variant(
        conn,
        content_item_id=content_item_id,
        job_type="text2image_soul_v2",
        scene_prompt=TRACER_PROMPT,
        brand_kit=fixture_kit(),
        headline="Deal yourself in this autumn",
        cta="Free on the App Store",
        port=HiggsfieldCLI(conn=conn),
        # The live tracer's budget is stated in this module's docstring: ~0.12
        # credits and a few cents of Haiku for the TWO gate calls. The real
        # sandbox panel would add fifteen more live calls to that figure without
        # the docstring changing, which is the quiet kind of cost growth D-62
        # was explicitly asked to keep visible. The sandbox's own live cost is
        # measured deliberately and once, in tests/test_sandbox_cost_ledger.py.
        sandbox_personas=NO_SANDBOX_PANEL,
        work_dir=tmp_path,
        on_poll_record=capture,
        aspect_ratio="1:1",
    )

    # -- the variant row ----------------------------------------------------
    row = conn.execute(
        "SELECT asset_path, qa_json, is_selected, generation_job_id "
        "FROM content_variants WHERE id = %s",
        (result["variant_id"],),
    ).fetchone()
    assert row is not None
    asset_path, qa_json, is_selected, gen_job_id = row
    assert asset_path == result["asset_path"]
    # The column is a LOCAL FILE, which is what `publish.upload.upload_asset`
    # requires of it. A URL here fails every generated publish (CR-01).
    assert pathlib.Path(asset_path).is_file()
    # SET equality, not list. `qa_json` is a Postgres `jsonb` column and jsonb
    # does not preserve key insertion order -- it stores keys sorted by length
    # then bytewise, so this round-trips as spec, phash, safety, aesthetic,
    # vision_qa however they were written. Gate ORDER is a property of the
    # engine and is asserted where it is actually observable, on the in-memory
    # dict in `test_all_five_gates_record_a_verdict`. Asserting it here would
    # be testing Postgres's storage layout and calling it cost discipline.
    assert set(qa_json) == set(qa_gates.GATE_ORDER)
    assert is_selected is True, f"a gate failed: {qa_json}"
    assert gen_job_id == result["generation_job_id"]

    # -- exactly one generation_jobs row, completed, priced ------------------
    jobs = conn.execute(
        "SELECT status, cost_usd, request_json FROM generation_jobs "
        "WHERE variant_id = %s",
        (result["variant_id"],),
    ).fetchall()
    assert len(jobs) == 1
    status, cost_usd, request_json = jobs[0]
    assert status == "completed"
    assert cost_usd == result["cost_usd"]
    # Raw credits preserved verbatim, so the unratified USD rate can be
    # recomputed from history without re-running a generation.
    assert Decimal(request_json["cost"]["credits"]) == result["credits"]
    assert request_json["cost"]["rate_ratified"] is False

    # -- the ledger: one generation row, two llm rows ------------------------
    ledger = conn.execute(
        "SELECT category, provider, amount_usd FROM cost_ledger "
        "WHERE asset_id = %s ORDER BY id",
        (asset_id,),
    ).fetchall()
    categories = [c for c, _, _ in ledger]
    assert categories.count("generation") == 1
    assert categories.count("llm") == 2
    assert categories[0] == "generation", (
        "the generation ledger row must be written BEFORE the platform call, "
        "so it precedes the QA gates' llm rows"
    )

    # -- the bytes RECORDED FOR PUBLISH still carry the manifest -------------
    info = verify_manifest(asset_path)
    assert info["validation_state"] == "Valid"
    assert info["digital_source_type"].endswith("compositeWithTrainedAlgorithmicMedia")
    # And the honest half: this is NOT platform-recognised disclosure. D-49's
    # caption route remains the control.
    assert info["platform_recognised_disclosure"] is None

    print(
        f"\nTRACER OK  credits={result['credits']}  usd={result['cost_usd']}  "
        f"job={result['job_id']}  statuses={[r.get('status') for r in seen]}"
    )
