r"""
Generation as a RESUMABLE, spend-guarded pipeline stage.

The property this file exists for
----------------------------------
`generate_variant` worked before this plan. What it did not do was survive a
process death: it submitted and then slept in a bounded poll loop, so a kill
between the two lost the wait, and re-entering the function created a SECOND
variant, a SECOND `generation_jobs` row and a SECOND paid generation. Every row
afterwards looks correct. That is the failure this file is written against, and
it is why the submit counter -- not the output artifact -- is the load-bearing
assertion in half of these tests.

The durable handle is the `generation_jobs` row: `provider_job_id` is committed
in the same statement that records the submit response, and `variant_context` on
the first row of a variant carries the headline, caption, shot list and layout a
later tick must replay. Nothing is remembered in the process.

Three refusals are asserted BEFORE any port call, because a guard that refuses
after the subprocess has launched has already spent the credits: the USD cap
(through the real state machine), the live vendor balance, and an unreadable
vendor balance.

No credits are spent. The port is a fake returning a locally generated PNG.
"""

from __future__ import annotations

import re

import dataclasses
import inspect
import json
import pathlib
import urllib.request
from decimal import Decimal

import pytest
from PIL import Image

from db import spend_guard
from generation import pipeline
from generation.brand_kit import BrandKitIncomplete
from generation.compositing import BrandKit
from generation.higgsfield_cli import CredentialsTorn
from generation.pipeline import GenerationPending, SubmitOutcomeUnknown
from generation.qa_gates import SafetyResult, VisionQAResult
from orchestrator import state_machine
from orchestrator.stages import generation_stage
from orchestrator.stages.generation_stage import ItemBrief, run_generation_stage
from tests.conftest import NO_SANDBOX_PANEL

ASSET = "ginrummysuper"
JOB_TYPE = "text2image_soul_v2"
SCENE = "an autumn card table still life, warm afternoon light, no people"

BRIEF = ItemBrief(
    occasion_brief="a calm Sunday afternoon card game",
    scene_prompt=SCENE,
    platform="instagram",
    job_type=JOB_TYPE,
    kind="image",
    params={"aspect_ratio": "4:5"},
)


# ---------------------------------------------------------------------------
# Fakes
# ---------------------------------------------------------------------------


class StagePort:
    """
    A `GenerationPort` that reports a job still running for N polls first.

    `submits` is the number that matters. A resume that re-submits produces a
    plausible variant for twice the credits, and the only observation that
    distinguishes it from a correct resume is this counter.
    """

    def __init__(self, image: pathlib.Path, *, busy_polls: int = 0) -> None:
        self.image = image
        self.submits = 0
        self.calls: list[str] = []
        self.busy_polls = busy_polls
        self._seen: dict[str, int] = {}
        self.poll_error: BaseException | None = None
        self.submit_error: BaseException | None = None

    def cost(self, job_type, prompt, **params):
        self.calls.append("cost")
        return Decimal("0.12")

    def submit(self, request):
        self.calls.append("submit")
        if self.submit_error is not None:
            # NOT counted as a submit: `subprocess.TimeoutExpired` means we do
            # not know whether the platform got it, which is the whole point.
            raise self.submit_error
        job_id = f"job-{self.submits}"
        self.submits += 1
        return {"job_id": job_id, "job_ids": [job_id], "raw": [job_id]}

    def poll(self, job_id):
        self.calls.append("poll")
        if self.poll_error is not None:
            raise self.poll_error
        seen = self._seen.get(job_id, 0)
        self._seen[job_id] = seen + 1
        if seen < self.busy_polls:
            return {"id": job_id, "status": "in_progress"}
        return {
            "id": job_id,
            "status": "completed",
            "result_url": self.image.as_uri(),
            "job_type": JOB_TYPE,
        }


class FakeCopy:
    hook = "Deal yourself in"
    caption = "A calm Sunday hand. Made with AI."
    cta = "Play free today"


def fake_copywriter(conn, **kwargs):
    return FakeCopy()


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


def garbled_classifier(image_path, *, schema, prompt, **kwargs):
    """A render the vision gate refuses. The picture is fine; the verdict is not."""
    if schema is VisionQAResult:
        return VisionQAResult(
            garbled_text=True,
            visible_artifacts=False,
            warped_logo=False,
            brand_color_match=True,
            aesthetic_score=8,
        )
    return SafetyResult(
        contains_minor=False, nsfw=False, gambling_positioning_violation=False
    )


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def background(tmp_path_factory) -> pathlib.Path:
    """A 4:5 background inside the spec gate's edge bounds. No credits."""
    path = tmp_path_factory.mktemp("bg") / "bg.png"
    Image.new("RGB", (1080, 1350), (28, 64, 44)).save(path)
    return path


@pytest.fixture(autouse=True)
def local_file_download(monkeypatch):
    """`httpx` does not speak `file://`; 03-06's live pass covers the real path."""

    def fake_download(url: str, dest: pathlib.Path) -> pathlib.Path:
        dest.parent.mkdir(parents=True, exist_ok=True)
        with urllib.request.urlopen(url) as fh:  # noqa: S310 - file:// in-test only
            dest.write_bytes(fh.read())
        return dest

    monkeypatch.setattr(pipeline, "_download", fake_download)


@pytest.fixture(autouse=True)
def a_generous_reserve_floor(monkeypatch):
    """
    An operator who HAS set a floor, so these tests exercise the stage rather
    than the fail-closed refusal. The refusal has its own tests below and in
    `tests/test_credit_floor.py`.
    """
    from config import settings

    monkeypatch.setattr(settings, "get_credit_reserve_floor", lambda **_: Decimal("100"))


@pytest.fixture(autouse=True)
def the_vendor_image_lane(monkeypatch):
    """
    This module drives the ART-DIRECTED lane, and its seeded asset happens to
    carry the Gin Rummy Super slug -- whose images go through the template lane
    since 2026-10-06 (`generation.grs_image_lane`). Kept on the lane these
    tests are about; the template lane's own tests re-enable it explicitly.
    """
    monkeypatch.setattr(generation_stage.grs_image_lane, "handles", lambda slug, kind: False)


@pytest.fixture()
def seeded(clean_b5_tables, clean_ops_tables, db_conn):
    """One active asset, one run, one planned image item."""
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, 'Gin Rummy Super', 'mobile gaming', 'active') RETURNING id",
        (ASSET,),
    ).fetchone()[0]
    run_id = state_machine.create_run(
        db_conn, asset_id, generation_stage.PIPELINE_TYPE, [generation_stage.STAGE_NAME]
    )
    stage_id = state_machine.load_stages(db_conn, run_id)[0]["id"]
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    return {
        "asset_id": asset_id,
        "run_id": run_id,
        "stage_id": stage_id,
        "item_id": item_id,
    }


def tick(db_conn, seeded, port, tmp_path, *, n=0, **kwargs):
    """One stage tick, with the seams the stage does not own supplied."""
    kwargs.setdefault("brief_for", lambda conn, item: BRIEF)
    kwargs.setdefault("classifier", passing_classifier)
    # This module drives the REAL `generate_variant` through the stage, so the
    # sandbox's production default (D-62's fifteen personas, judged by a live
    # bounded Haiku call each) would fire on every tick here. Not about the
    # sandbox; see `tests.conftest.NO_SANDBOX_PANEL`.
    kwargs.setdefault("sandbox_personas", NO_SANDBOX_PANEL)
    kwargs.setdefault("copywriter", fake_copywriter)
    kwargs.setdefault("brand_kit", BrandKit(palette={"headline": "#FFFFFF"}))
    kwargs.setdefault("balance_reader", lambda: Decimal("912.84"))
    return run_generation_stage(
        seeded["run_id"],
        seeded["stage_id"],
        db_conn,
        port=port,
        work_dir=tmp_path / f"work-{n}",
        **kwargs,
    )


def jobs_for(db_conn, item_id):
    return db_conn.execute(
        "SELECT g.id, g.status, g.request_json FROM generation_jobs g "
        "JOIN content_variants v ON v.id = g.variant_id "
        "WHERE v.content_item_id = %s ORDER BY g.id",
        (item_id,),
    ).fetchall()


# ---------------------------------------------------------------------------
# 1. Two ticks, one job, no resubmit
# ---------------------------------------------------------------------------


def test_a_submit_on_one_tick_is_polled_to_completion_on_the_next(
    seeded, db_conn, background, tmp_path
):
    """
    The core resume property, end to end on the image lane.

    Tick 1 submits and finds the job still running, so it ENDS -- it does not
    sit in a sleep loop holding a stage claim through a render. Tick 2 finds the
    persisted row, polls it, and carries on through composite, gates, C2PA and
    upload to a selected variant.
    """
    port = StagePort(background, busy_polls=1)

    first = tick(db_conn, seeded, port, tmp_path, n=1)
    assert first["started"] == []
    assert len(first["pending"]) == 1
    assert first["pending"][0]["provider_job_id"] == "job-0"

    rows = jobs_for(db_conn, seeded["item_id"])
    assert len(rows) == 1
    assert rows[0][1] == "running"
    # The handle is COMMITTED, which is the only reason tick 2 can find it.
    assert rows[0][2][pipeline.PROVIDER_JOB_ID_KEY] == "job-0"

    second = tick(db_conn, seeded, port, tmp_path, n=2)
    assert len(second["resumed"]) == 1
    assert second["started"] == []
    assert second["pending"] == []

    # ONE submit across BOTH ticks. This is the assertion the whole file is for.
    assert port.submits == 1
    assert len(jobs_for(db_conn, seeded["item_id"])) == 1

    variant = db_conn.execute(
        "SELECT is_selected, asset_path, caption_text FROM content_variants "
        "WHERE content_item_id = %s",
        (seeded["item_id"],),
    ).fetchall()
    assert len(variant) == 1
    assert variant[0][0] is True
    # `asset_path` is a LOCAL FILE, because that is what the only two readers of
    # this column require: `publish/orchestrator._content_ref` hands it to
    # `publish.upload.upload_asset`, which refuses anything that is not a file
    # on this machine, and `ops/submit.run_submit` writes a file path into it
    # for a hand-made post. This assertion used to require an
    # `https://example.invalid/...` prefix, which pinned the injected stub's
    # return value and let CR-01 through.
    assert pathlib.Path(variant[0][1]).is_file()
    assert variant[0][2] == FakeCopy.caption

    assert db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (seeded["item_id"],)
    ).fetchone()[0] == generation_stage.STATUS_GENERATED


def test_the_second_tick_does_not_start_the_item_again(
    seeded, db_conn, background, tmp_path
):
    """
    The other half of the same guarantee, and a different bug.

    Tick 1 leaves the item at 'planned' with a variant in flight. If the submit
    pass did not exclude items that already have a variant, tick 2 would resume
    the first job AND start a second one for the same item -- two variants, two
    generations, one post.
    """
    port = StagePort(background, busy_polls=5)
    tick(db_conn, seeded, port, tmp_path, n=1)
    tick(db_conn, seeded, port, tmp_path, n=2)
    tick(db_conn, seeded, port, tmp_path, n=3)

    assert port.submits == 1
    assert (
        db_conn.execute(
            "SELECT count(*) FROM content_variants WHERE content_item_id = %s",
            (seeded["item_id"],),
        ).fetchone()[0]
        == 1
    )


# ---------------------------------------------------------------------------
# 2. Killed after submit
# ---------------------------------------------------------------------------


def test_a_process_killed_after_submit_resumes_without_resubmitting(
    seeded, db_conn, background, tmp_path
):
    """
    REQ-014 at the generation boundary.

    The kill is simulated with a BaseException, which is faithful rather than
    convenient: it escapes every `except Exception` in the pipeline, so the
    `generation_jobs` row is left exactly as an abrupt process death leaves it
    -- 'running', with its handle, and with NO error written. A row that had
    been marked 'failed' on the way out would be an easier test and a different
    situation entirely.
    """
    port = StagePort(background)
    port.poll_error = KeyboardInterrupt("killed mid-poll")

    with pytest.raises(KeyboardInterrupt):
        tick(db_conn, seeded, port, tmp_path, n=1)

    assert port.submits == 1
    rows = jobs_for(db_conn, seeded["item_id"])
    assert len(rows) == 1
    assert rows[0][1] == "running"
    assert (
        db_conn.execute(
            "SELECT error FROM generation_jobs WHERE id = %s", (rows[0][0],)
        ).fetchone()[0]
        is None
    )

    port.poll_error = None
    result = tick(db_conn, seeded, port, tmp_path, n=2)

    assert port.submits == 1
    assert len(result["resumed"]) == 1
    assert len(jobs_for(db_conn, seeded["item_id"])) == 1


def test_a_resumed_row_with_no_handle_is_reconciliation_not_a_retry(
    seeded, db_conn, background, tmp_path
):
    """
    The one resume that must NOT proceed.

    A row in 'submitted' with no `provider_job_id` has two possible histories --
    the process died just before the submit, or just after it with the handle
    unwritten -- and the database cannot tell them apart. Only one is free to
    retry. Guessing wrong pays twice for one image, so this refuses and names
    reconciliation.

    The refusal is a per-ITEM outcome, not a stage crash (CR-02). This test used
    to assert `pytest.raises(SubmitOutcomeUnknown)` off the stage, which pinned
    the wedge as the contract: a failed run is not resumable, so the next tick
    built a fresh run and died here again, forever.
    """
    port = StagePort(background, busy_polls=5)
    tick(db_conn, seeded, port, tmp_path, n=1)

    job_id = jobs_for(db_conn, seeded["item_id"])[0][0]
    db_conn.execute(
        "UPDATE generation_jobs SET status = 'submitted', "
        "request_json = request_json - %s WHERE id = %s",
        (pipeline.PROVIDER_JOB_ID_KEY, job_id),
    )

    before = port.submits
    result = tick(db_conn, seeded, port, tmp_path, n=2)

    # The refusal itself: nothing was resubmitted.
    assert port.submits == before
    assert result["resumed"] == []
    assert len(result["unresumable"]) == 1
    parked = result["unresumable"][0]
    assert parked["reason"] == "reconciliation_required"
    assert "reconcile" in parked["why"]
    assert SubmitOutcomeUnknown.__name__ in parked["why"]


def test_a_variant_with_no_replay_record_is_recorded_never_regenerated(
    seeded, db_conn, background, tmp_path
):
    """
    A variant whose `variant_context` is absent -- one created before stage-tick
    resume existed, or by a caller that bypassed `generate_variant`.

    Inventing a replacement brief would publish words nobody wrote and spend
    credits doing it, so the tick dead-letters it and moves on.
    """
    port = StagePort(background, busy_polls=5)
    tick(db_conn, seeded, port, tmp_path, n=1)
    job_id = jobs_for(db_conn, seeded["item_id"])[0][0]
    db_conn.execute(
        "UPDATE generation_jobs SET request_json = request_json - %s WHERE id = %s",
        (pipeline.VARIANT_CONTEXT_KEY, job_id),
    )

    before = port.submits
    result = tick(db_conn, seeded, port, tmp_path, n=2)

    assert len(result["unresumable"]) == 1
    assert port.submits == before
    assert (
        db_conn.execute(
            "SELECT count(*) FROM dead_letter WHERE stage_id = %s",
            (seeded["stage_id"],),
        ).fetchone()[0]
        == 1
    )


# ---------------------------------------------------------------------------
# CR-02 -- an ambiguous submit must not wedge generation permanently
# ---------------------------------------------------------------------------


def _plant_the_ambiguous_submit(db_conn, seeded, background, tmp_path):
    """
    Reproduce the exact state a hung `hf.exe` leaves behind, through the code.

    Not hand-written SQL: the value of this setup is that `_submit_and_poll`
    decides what to write. It classifies `subprocess.TimeoutExpired` as
    AMBIGUOUS and deliberately leaves the row 'submitted' WITH an error and
    WITHOUT a handle -- "we told them, we do not know what happened" -- rather
    than claiming 'failed'. That is correct, and it is also the precondition for
    the wedge.
    """
    import subprocess

    port = StagePort(background)
    port.submit_error = subprocess.TimeoutExpired(
        cmd=["hf.exe", "generate", "create"], timeout=120
    )

    # Tick 1 pages, which is right: an ambiguous submit may have queued and
    # charged for a job whose handle never reached us. `TimeoutExpired` is not a
    # `GenerationFailed`, so it escapes the stage exactly as it did before.
    with pytest.raises(subprocess.TimeoutExpired):
        tick(db_conn, seeded, port, tmp_path, n=1)

    rows = jobs_for(db_conn, seeded["item_id"])
    assert len(rows) == 1
    assert rows[0][1] == "submitted"
    assert pipeline.PROVIDER_JOB_ID_KEY not in rows[0][2]

    port.submit_error = None
    return port


def test_an_ambiguous_submit_does_not_wedge_generation_forever(
    seeded, db_conn, background, tmp_path
):
    r"""
    The permanent wedge, reproduced and then drained.

    02:40, hf.exe hangs on one submit. Before CR-02 was fixed, from then on:

      * `pending_variants` returns that variant on every tick, because its job
        is 'submitted' and `asset_path` is NULL;
      * the resume raises `SubmitOutcomeUnknown`, which IS a `GenerationFailed`
        and was NOT caught;
      * the stage dies, the state machine writes a dead_letter and pages;
      * 'failed' is not in `ACTIVE_RUN_STATUSES`, so the next tick does not
        resume the dead run -- it builds a FRESH one and dies at the same
        variant.

    A page every 30 minutes forever, and zero new generation for the asset,
    because the resume pass runs before the submit pass and never reached it.
    Recovery needed a human editing `generation_jobs` by hand.

    The two assertions that matter are the last two: the variant leaves the
    resume set STRUCTURALLY (not by a flag a later tick can ignore), and the
    very same tick goes on to start real new work.
    """
    port = _plant_the_ambiguous_submit(db_conn, seeded, background, tmp_path)
    wedged_variant = pipeline.pending_variants(db_conn, seeded["asset_id"])
    assert len(wedged_variant) == 1

    # A second planned item, so "did the stage get past the wedge" is observable
    # as work rather than as an empty list.
    second_item = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'planned') RETURNING id",
        (seeded["asset_id"],),
    ).fetchone()[0]

    result = tick(db_conn, seeded, port, tmp_path, n=2)

    # 1. The refusal is a per-item outcome, not a stage crash.
    assert len(result["unresumable"]) == 1
    parked = result["unresumable"][0]
    assert parked["variant_id"] == wedged_variant[0]
    assert parked["reason"] == "reconciliation_required"

    # 2. Structural exclusion: the job row no longer matches the query that
    #    kept handing the variant back.
    assert pipeline.pending_variants(db_conn, seeded["asset_id"]) == []
    status, error = db_conn.execute(
        "SELECT status, error FROM generation_jobs WHERE variant_id = %s",
        (wedged_variant[0],),
    ).fetchone()
    assert status == "needs_reconciliation"
    # 'failed' would be a CLAIM -- "this did not happen" -- and that is the one
    # thing nobody knows here. The FIRST error survives, so the row still says
    # what actually happened rather than what the parking pass thought of it.
    assert "TimeoutExpired" in error

    # 3. The item is terminal where an operator queries, and it says what to do
    #    (WR-13: it used to sit at 'planned' forever, in neither pass).
    assert db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (seeded["item_id"],)
    ).fetchone()[0] == generation_stage.STATUS_NEEDS_RECONCILIATION

    # 4. The drain: the SAME tick started the next item. This is the property
    #    that was lost, and it is not asserted anywhere else.
    assert result["started"] == [
        db_conn.execute(
            "SELECT id FROM content_variants WHERE content_item_id = %s",
            (second_item,),
        ).fetchone()[0]
    ]
    assert db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (second_item,)
    ).fetchone()[0] == generation_stage.STATUS_GENERATED


def test_the_wedged_variant_is_never_revisited_on_later_ticks(
    seeded, db_conn, background, tmp_path
):
    """
    The other half: parking is permanent, and it costs one dead letter, not one
    per tick.

    A handler that dead-lettered without moving the job rows would satisfy every
    assertion about tick 2 and still page every 30 minutes forever -- the
    original bug wearing a handled outcome's clothes.
    """
    port = _plant_the_ambiguous_submit(db_conn, seeded, background, tmp_path)

    second = tick(db_conn, seeded, port, tmp_path, n=2)
    third = tick(db_conn, seeded, port, tmp_path, n=3)
    fourth = tick(db_conn, seeded, port, tmp_path, n=4)

    assert len(second["unresumable"]) == 1
    assert third["unresumable"] == []
    assert fourth["unresumable"] == []

    # One dead letter for the whole episode. `_plant_the_ambiguous_submit`
    # raises out of the stage without the state machine around it, so nothing
    # else has written one.
    assert (
        db_conn.execute(
            "SELECT count(*) FROM dead_letter WHERE stage_id = %s",
            (seeded["stage_id"],),
        ).fetchone()[0]
        == 1
    )


# ---------------------------------------------------------------------------
# 3. The spend refusals, all BEFORE any port call
# ---------------------------------------------------------------------------


def test_an_over_cap_ledger_refuses_the_launch_and_pages(
    seeded, db_conn, background, tmp_path, monkeypatch
):
    """
    Driven through the REAL state machine, not the stage body.

    The USD cap is checked between deciding a stage is next and CLAIMING it, so
    a refusal leaves the stage 'pending' and the run resumable -- it is not a
    stage failure, the stage never ran. That distinction is why the exception
    propagates instead of being dead-lettered, and this test pins both halves:
    the operator is paged, and the stage stays claimable once the window rolls.
    """
    db_conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, 'video_producer', 'higgsfield', 'generation', %s, 'seed')",
        (seeded["asset_id"], Decimal("400.0000")),
    )

    port = StagePort(background)
    monkeypatch.setitem(
        state_machine.STAGE_REGISTRY,
        generation_stage.STAGE_NAME,
        lambda **kw: tick(db_conn, seeded, port, tmp_path),
    )

    pages: list[tuple] = []

    class RecordingNotifier:
        def page(self, title, body, **meta):
            pages.append((title, body, meta))

    with pytest.raises(spend_guard.SpendCapExceeded):
        state_machine.resume_run(db_conn, seeded["run_id"], notifier=RecordingNotifier())

    # Not one call to the vendor. A breaker that trips after the subprocess has
    # launched has already spent what it exists to prevent.
    assert port.calls == []
    assert len(pages) == 1
    assert "Spend cap" in pages[0][0]
    assert (
        db_conn.execute(
            "SELECT status FROM pipeline_stages WHERE id = %s", (seeded["stage_id"],)
        ).fetchone()[0]
        == "pending"
    )


def test_a_live_balance_below_the_floor_refuses_before_any_port_call(
    seeded, db_conn, background, tmp_path
):
    """
    The half `cost_ledger` cannot see.

    The ledger here is EMPTY -- this system has spent nothing this window, so
    the USD cap is nowhere near tripping. The pool is drained anyway, because it
    is shared with the operator's manual Studio use. Without this check the
    stage launches, generates, and dies on a vendor error mid-cycle.

    Operator 2026-10-13: an exhausted balance holds only the lanes that spend
    it. The stage no longer fails, but the vendor is still never called: the
    art-directed item waits in the queue, untouched, for the top-up.
    """
    port = StagePort(background)
    outcome = tick(db_conn, seeded, port, tmp_path, balance_reader=lambda: Decimal("4"))
    assert port.calls == []
    held = outcome.get("held_no_credits") or []
    assert held, outcome
    for item_id in held:
        assert db_conn.execute(
            "SELECT status FROM content_items WHERE id = %s", (item_id,)
        ).fetchone()[0] == "planned"


def test_an_exhausted_balance_still_builds_the_lanes_that_spend_nothing(
    seeded, db_conn, background, tmp_path, monkeypatch
):
    """The cut lane spends no credits, so a zero balance must not stop it."""
    from generation import grs_cut

    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video', 'planned') RETURNING id",
        (seeded["asset_id"],),
    ).fetchone()[0]
    db_conn.commit()

    class StubPlan:
        key = "B1:H01:0"

        def describe(self):
            return "stub plan"

    called = {}

    def fake_cut(conn, **kwargs):
        called["item"] = kwargs["content_item_id"]
        raise RuntimeError("stub renderer")

    monkeypatch.setattr(grs_cut, "plan_for", lambda *a, **k: StubPlan())
    monkeypatch.setattr(pipeline, "generate_cut_variant", fake_cut)
    port = StagePort(background)
    tick(db_conn, seeded, port, tmp_path, balance_reader=lambda: Decimal("0"), max_items=3)
    assert called.get("item") == item_id
    assert port.calls == []


def test_an_unreadable_balance_refuses_before_any_port_call(
    seeded, db_conn, background, tmp_path
):
    """"We could not ask the vendor" is never "the vendor has credits"."""

    def unreachable():
        raise RuntimeError("hf.exe timed out")

    port = StagePort(background)
    with pytest.raises(spend_guard.CreditBalanceUnreadable):
        tick(db_conn, seeded, port, tmp_path, balance_reader=unreachable)
    assert port.calls == []


def test_a_torn_credential_reaches_the_stage_boundary_as_itself(
    seeded, db_conn, background, tmp_path
):
    """
    WR-01, asserted where it is actually wired.

    `tests/test_credit_floor.py` proves `check_credit_floor` honours
    `reraise_types`; this proves the composition root PASSES it. Without the
    argument the guard's `except Exception` converts a torn credential into
    `CreditBalanceUnreadable`, whose `reason` tells the 3am operator to fix the
    vendor connection -- while the right move is to re-authenticate and, above
    all, not retry.

    `credit_balance` is also the production default here, and `workspace list`
    is the command 03-RESEARCH measured silently rotating the token, so this is
    not a hypothetical path: it is the most likely place a torn credential is
    first observed.
    """

    def torn():
        raise CredentialsTorn("credentials.json unparseable")

    port = StagePort(background)
    with pytest.raises(CredentialsTorn):
        tick(db_conn, seeded, port, tmp_path, balance_reader=torn)
    assert port.calls == []


@pytest.mark.parametrize(
    ("platform", "expect_link_in_caption"),
    # BOTH True since D-70 (2026-09-11): the operator asked that every post on
    # every channel carry a tracked link. The parametrisation is KEPT with both
    # channels rather than collapsed to one, because the property under test is
    # that the stage reads the per-channel answer from the record instead of
    # deciding for itself -- and that is only checkable channel by channel. The
    # day a third channel wants the link left out, this is where it is proven.
    [("instagram", True), ("facebook", True)],
)
def test_the_caption_link_is_per_channel_but_the_column_is_not(
    seeded, db_conn, background, tmp_path, platform, expect_link_in_caption
):
    """
    WR-04. `attribution_for_post` returns two values and both are load-bearing.

    The stage computed `in_caption` and threw it away, then passed the URL to
    `generate_copy` -- where an explicit `attribution_url` OVERRIDES the
    per-channel branch. Result: the raw link glued onto every caption, including
    Instagram's, where it does not linkify. The first post to 1,885 followers
    would have carried a naked `https://gin.sng.link/...?pcrid=<uuid>` after the
    AI disclosure.

    Parametrized over both channels because either half alone was satisfiable by
    a wrong implementation: "never pass it" broke Facebook, "always pass it" was
    the bug.

    D-70 then made the expected answer True for both, which does NOT make this
    test vacuous: what it checks is that the stage reads `in_caption` from
    `attribution_for_post` rather than hardcoding an answer, and the column
    assertion below is unchanged. The WR-04 history above is kept because the
    failure it describes is one line away from returning.

    The COLUMN is asserted too, and separately, because it is the thing that
    must NOT become per-channel: Stage 6 needs the per-post identifier on the
    row whatever route the link took to a human.
    """
    seen: list[dict] = []

    def recording_copywriter(conn, **kwargs):
        seen.append(kwargs)
        return FakeCopy()

    port = StagePort(background)
    brief = dataclasses.replace(BRIEF, platform=platform)
    result = tick(
        db_conn,
        seeded,
        port,
        tmp_path,
        n=1,
        brief_for=lambda conn, item: brief,
        copywriter=recording_copywriter,
    )
    assert len(result["started"]) == 1
    assert len(seen) == 1

    passed = seen[0]["attribution_url"]
    if expect_link_in_caption:
        assert passed and passed.startswith("http")
    else:
        assert passed is None, (
            "the stage handed the copywriter a link for a channel whose captions "
            "do not linkify; an explicit attribution_url overrides the "
            "per-channel policy inside generate_copy"
        )

    # The row records it either way.
    stored = db_conn.execute(
        "SELECT attribution_url FROM content_variants WHERE id = %s",
        (result["started"][0],),
    ).fetchone()[0]
    # D-70: the post identifier is a PATH SEGMENT now, not `?pcrid=`. What this
    # assertion is FOR is unchanged -- the column carries the per-post
    # identifier whatever route the link took to a human -- so it checks for the
    # uuid itself rather than for one provider's parameter spelling.
    item_uuid = db_conn.execute(
        "SELECT ci.uuid::text FROM content_items ci "
        " JOIN content_variants cv ON cv.content_item_id = ci.id "
        " WHERE cv.id = %s",
        (result["started"][0],),
    ).fetchone()[0]
    assert stored and item_uuid in stored


def test_the_production_balance_reader_can_record_a_rotation(
    seeded, db_conn, background, tmp_path, monkeypatch
):
    """
    WR-02. The production reader runs with a `conn`, so a rotation is recorded.

    `check_credit_floor` invokes the reader as `balance_reader()`, so passing
    the bare `credit_balance` gave it `conn=None` -- and
    `call_with_credential_watch(..., conn=None)` writes no event. The credential
    watch was fully built, and its MOST FREQUENT production trigger was
    forensically blind: the balance read runs `workspace list` on every tick,
    which 03-RESEARCH measured silently rotating the token [V, 2026-09-03].

    So this test injects NO `balance_reader` -- the point is the production
    default -- and fakes only the two things below `credit_balance`: the
    subprocess and the credential fingerprint.
    """
    from generation import higgsfield_cli

    monkeypatch.setattr(
        higgsfield_cli, "WORKSPACE_CONFIG_PATH", tmp_path / "absent.json"
    )
    monkeypatch.setattr(
        higgsfield_cli,
        "_run",
        lambda *a, **k: [
            {"id": "ws-1", "credits": 912.84, "is_selected": True},
        ],
    )

    # A rotation across the call: both snapshots usable, refresh fingerprint
    # changed. That is the branch REQ-015 cares about -- an access token renewed
    # against an unchanged refresh token is routine; a changed refresh token is
    # the one that can strand the account if a crash lands in its window.
    snapshots = iter(
        [
            {"present": True, "access_fp": "a1", "refresh_fp": "r1"},
            {"present": True, "access_fp": "a2", "refresh_fp": "r2"},
        ]
    )
    monkeypatch.setattr(higgsfield_cli, "_snapshot", lambda: next(snapshots))

    port = StagePort(background)
    tick(db_conn, seeded, port, tmp_path, brief_for=None, balance_reader=None)

    rows = db_conn.execute(
        "SELECT detail FROM events WHERE category = %s",
        ("higgsfield.credential_rotated",),
    ).fetchall()
    assert len(rows) == 1, (
        "the rotation went unrecorded, which means the production balance "
        "reader ran without a conn"
    )
    detail = rows[0][0]
    if isinstance(detail, str):
        detail = json.loads(detail)
    assert detail["context"] == "workspace list"
    # Fingerprints only. A raw token in the forensic log would be worse than no
    # log at all.
    assert detail["after"]["refresh_fp"] == "r2"
    assert "refresh_token" not in json.dumps(detail)


def test_the_reconciliation_event_carries_both_numbers(
    seeded, db_conn, background, tmp_path
):
    port = StagePort(background, busy_polls=5)
    tick(db_conn, seeded, port, tmp_path)
    detail = db_conn.execute(
        "SELECT detail FROM events WHERE category = 'spend.reconciled' ORDER BY id"
    ).fetchone()[0]
    if isinstance(detail, str):
        detail = json.loads(detail)
    assert detail["balance_credits"] == "912.84"
    assert detail["ledger_usd"] is not None
    assert detail["stage_name"] == generation_stage.STAGE_NAME


# ---------------------------------------------------------------------------
# 4. A gate failure is an OUTCOME, not a stage crash
# ---------------------------------------------------------------------------


def test_a_gate_failure_dead_letters_the_variant_and_the_stage_completes(
    seeded, db_conn, background, tmp_path
):
    """
    A bad render is an expected result of generating, not a broken stage.

    Raising here would mark the stage 'failed', take it out of the resumable set
    and page an operator about the vision gate doing its job. What it must also
    not do is leave the item eligible for the next tick -- regenerating an item
    the gates refused is a credit loop wearing a retry's costume.
    """
    port = StagePort(background)
    result = tick(db_conn, seeded, port, tmp_path, classifier=garbled_classifier)

    # A vision refusal is a STOCHASTIC gate, so the item gets exactly one
    # automatic re-render of the same brief before it is terminal -- two
    # gate_failed records (the original and the retry), two variants, two
    # submits, and then nothing, ever, without a human.
    assert len(result["gate_failed"]) == 2
    assert port.submits == 2
    rows = db_conn.execute(
        "SELECT id, is_selected, qa_json FROM content_variants "
        "WHERE content_item_id = %s ORDER BY id",
        (seeded["item_id"],),
    ).fetchall()
    assert len(rows) == 2
    variant_id, selected, qa = rows[0]
    assert selected is False
    assert qa["vision_qa"]["passed"] is False
    assert all(r[1] is False for r in rows)

    # ONE dead letter, for the LAST attempt -- not one per refused render.
    #
    # A dead letter means a human must look at this, and that is false while the
    # system is about to re-render the same brief itself. The first refusal logs
    # `generation.refusal_retryable` and stays silent; the retry's refusal is
    # the end of the road, so it is the one that pages. Before 2026-09-19 both
    # wrote one, and three of those in six hours bench an entire asset through
    # `orchestrator/main.py`'s failure backoff -- which a single image item
    # working through its four attempts can do on its own.
    letters = db_conn.execute(
        "SELECT error_payload FROM dead_letter WHERE stage_id = %s ORDER BY id",
        (seeded["stage_id"],),
    ).fetchall()
    assert len(letters) == 1, letters
    payload = letters[0][0]
    if isinstance(payload, str):
        payload = json.loads(payload)
    assert payload["reason"] == "qa_gates_failed"
    assert payload["variant_id"] == rows[-1][0]
    # The verdicts travel WITH the dead letter, so an operator reading it at 3am
    # learns which gate refused without a second query.
    assert payload["qa_json"]["vision_qa"]["passed"] is False

    # The deferred one is not lost, it is just not a page: the event records
    # which render was refused and where its bytes were kept.
    deferred = db_conn.execute(
        "SELECT detail FROM events WHERE category = 'generation.refusal_retryable'"
    ).fetchall()
    assert len(deferred) == 1
    detail = deferred[0][0]
    if isinstance(detail, str):
        detail = json.loads(detail)
    assert detail["variant_id"] == variant_id

    assert db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (seeded["item_id"],)
    ).fetchone()[0] == generation_stage.STATUS_GATE_FAILED

    # And the next tick does not regenerate it -- the retry budget is spent,
    # structurally (two variants exist), so later ticks find nothing to do.
    before = port.submits
    tick(db_conn, seeded, port, tmp_path, n=2, classifier=garbled_classifier)
    assert port.submits == before


# ---------------------------------------------------------------------------
# 4b. The bounded stochastic retry: one toss, never for a deliberate refusal
# ---------------------------------------------------------------------------
#
# Before this existed EVERY gate refusal was terminal: a one-off vision flake
# or a pHash collision permanently forfeited the calendar slot, and only
# `ops/regenerate.py` -- a human, a reason, a fresh art-direction call --
# could get it back. The retry replays the SAME persisted brief exactly once,
# ledgered and cap-checked through `generate_variant` like any generation, and
# never fires for a refusal that judged the CONTENT (compliance, safety, the
# D-69 panel block) rather than one render's pixels.


class TwoImagePort(StagePort):
    """A port whose second render is a genuinely different picture.

    The retry regenerates the same brief, and with `StagePort` returning one
    fixed file the retry would be pixel-identical to the refused render --
    which the pHash gate then correctly refuses as a duplicate. Production
    renders are stochastic; this port models that."""

    def __init__(self, images):
        super().__init__(images[0])
        self.images = list(images)
        self._by_job: dict[str, pathlib.Path] = {}

    def submit(self, request):
        answer = super().submit(request)
        self._by_job[answer["job_id"]] = self.images[
            (self.submits - 1) % len(self.images)
        ]
        return answer

    def poll(self, job_id):
        record = super().poll(job_id)
        if record.get("status") == "completed":
            record["result_url"] = self._by_job[job_id].as_uri()
        return record


@pytest.fixture()
def second_background(tmp_path_factory) -> pathlib.Path:
    """A 4:5 background pHash-distant from `background`'s flat field."""
    import random

    rng = random.Random(68)
    image = Image.new("RGB", (1080, 1350))
    image.putdata(
        [
            (rng.randrange(256), rng.randrange(256), rng.randrange(256))
            for _ in range(1080 * 1350)
        ]
    )
    path = tmp_path_factory.mktemp("bg2") / "bg2.png"
    image.save(path)
    return path


def test_a_stochastic_failure_retries_once_and_a_clean_retry_is_selected(
    seeded, db_conn, background, second_background, tmp_path
):
    """
    The recovery this exists to buy: gate noise costs a re-render, not the
    slot. The first render fails vision; the retry -- the same brief, the same
    approved words -- passes everything and the item ends 'generated'.
    """
    calls = {"vision": 0}

    def flaky_classifier(image_path, *, schema, prompt, **kwargs):
        if schema is VisionQAResult:
            calls["vision"] += 1
            return VisionQAResult(
                garbled_text=calls["vision"] == 1,
                visible_artifacts=False,
                warped_logo=False,
                brand_color_match=True,
                aesthetic_score=8,
            )
        return SafetyResult(
            contains_minor=False, nsfw=False, gambling_positioning_violation=False
        )

    port = TwoImagePort([background, second_background])
    result = tick(db_conn, seeded, port, tmp_path, classifier=flaky_classifier)

    assert port.submits == 2
    assert len(result.get("retried", [])) == 1
    assert db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (seeded["item_id"],)
    ).fetchone()[0] == generation_stage.STATUS_GENERATED

    # The retry replayed the PERSISTED brief -- same scene prompt, same words
    # the first render's gates judged -- not a fresh direction call.
    requests = [
        r[2] if isinstance(r[2], dict) else json.loads(r[2])
        for r in jobs_for(db_conn, seeded["item_id"])
    ]
    assert len(requests) == 2
    assert requests[0]["prompt"].startswith(SCENE)
    assert requests[1]["prompt"].startswith(SCENE)

    # Event-logged, before the spend, with what it was reacting to.
    events = db_conn.execute(
        "SELECT detail FROM events WHERE category = 'generation.stochastic_retry'"
    ).fetchall()
    assert len(events) == 1
    detail = events[0][0] if isinstance(events[0][0], dict) else json.loads(events[0][0])
    assert detail["content_item_id"] == seeded["item_id"]
    assert "vision_qa" in detail["failed_gates"]


def test_the_retry_is_ledgered_and_runs_through_the_spend_guard(
    seeded, db_conn, background, second_background, tmp_path
):
    """
    REQ-009: the retry is a generation like any other -- its clip is priced,
    its ledger row written before the platform call, by the same code path.
    Two submits, two 'generation' ledger rows.
    """
    port = TwoImagePort([background, second_background])
    tick(db_conn, seeded, port, tmp_path, classifier=garbled_classifier)

    rows = db_conn.execute(
        "SELECT count(*) FROM cost_ledger WHERE asset_id = %s "
        "AND category = 'generation'",
        (seeded["asset_id"],),
    ).fetchone()[0]
    assert rows == port.submits == 2


def test_a_safety_refusal_is_never_retried(seeded, db_conn, background, tmp_path):
    """
    The deliberate half of the split. An 18+ refusal is a judgement about the
    CONTENT with no override path -- looping against it terminates at the
    frame that finally slips past, which is the exact argument `generate_copy`
    makes for never retrying compliance. One submit, one variant, terminal.
    """

    def minor_classifier(image_path, *, schema, prompt, **kwargs):
        if schema is VisionQAResult:
            return VisionQAResult(
                garbled_text=False,
                visible_artifacts=False,
                warped_logo=False,
                brand_color_match=True,
                aesthetic_score=8,
            )
        return SafetyResult(
            contains_minor=True, nsfw=False, gambling_positioning_violation=False
        )

    port = StagePort(background)
    result = tick(db_conn, seeded, port, tmp_path, classifier=minor_classifier)

    assert port.submits == 1
    assert len(result["gate_failed"]) == 1
    assert result.get("retried", []) == []
    count = db_conn.execute(
        "SELECT count(*) FROM content_variants WHERE content_item_id = %s",
        (seeded["item_id"],),
    ).fetchone()[0]
    assert count == 1
    assert db_conn.execute(
        "SELECT count(*) FROM events WHERE category = 'generation.stochastic_retry'"
    ).fetchone()[0] == 0

    # And it PAGES on the first refusal, because nothing will follow it. The
    # deferral added 2026-09-19 is conditional on a retry actually coming; a
    # deliberate refusal has none, so the dead letter is written immediately and
    # no `refusal_retryable` event is logged.
    assert db_conn.execute(
        "SELECT count(*) FROM dead_letter WHERE stage_id = %s",
        (seeded["stage_id"],),
    ).fetchone()[0] == 1
    assert db_conn.execute(
        "SELECT count(*) FROM events WHERE category = 'generation.refusal_retryable'"
    ).fetchone()[0] == 0


def test_the_retry_budget_is_higher_for_images_than_for_video():
    """
    Operator 2026-09-12, keeping D-68: the image MODEL draws the copy block and
    garbles it often enough to gate-fail, so a cheap still (~2 credits) gets
    more automatic tosses to land clean text. Video is ~$1.65 of Kling clips a
    render and keeps the single retry -- a coin-flip there is worth a human's
    regenerate ceremony, not three automatic re-renders. An unknown lane gets
    the conservative default.
    """
    assert generation_stage._max_stochastic_attempts("image") == 4
    assert generation_stage._max_stochastic_attempts("video") == 2
    assert (
        generation_stage._max_stochastic_attempts("carousel")
        == generation_stage.DEFAULT_MAX_STOCHASTIC_ATTEMPTS
    )
    assert generation_stage._max_stochastic_attempts("image") > (
        generation_stage._max_stochastic_attempts("video")
    ), "the whole point of the split is more tosses for the cheap lane"


def test_the_stochastic_split_is_what_the_helper_says_it_is():
    """The classification rules, held directly -- no DB, no render."""
    ran_and_failed = {"passed": False, "skipped": False}
    passed = {"passed": True, "skipped": False}
    skipped = {"passed": False, "skipped": True}

    # Nothing to judge is not "retry it".
    assert not generation_stage._stochastic_only_failure(None)
    assert not generation_stage._stochastic_only_failure({})

    # A stochastic gate that RAN and refused: retryable.
    assert generation_stage._stochastic_only_failure(
        {"spec": passed, "phash": passed, "vision_qa": ran_and_failed}
    )
    # Skipped verdicts are consequences, not failures of their own.
    assert generation_stage._stochastic_only_failure(
        {"spec": ran_and_failed, "vision_qa": skipped, "safety": skipped}
    )

    # The three deliberate refusals veto, whatever else failed.
    assert not generation_stage._stochastic_only_failure(
        {"vision_qa": ran_and_failed, "safety": ran_and_failed}
    )
    from generation.qa_gates import COMPLIANCE_KEY
    from sandbox.gates import SANDBOX_BLOCK_KEY

    assert not generation_stage._stochastic_only_failure(
        {COMPLIANCE_KEY: {"passed": False}, "spec": ran_and_failed}
    )
    assert not generation_stage._stochastic_only_failure(
        {"vision_qa": ran_and_failed, SANDBOX_BLOCK_KEY: {"blocked": True}}
    )


# ---------------------------------------------------------------------------
# 5. Scope: what a tick will and will not pick up
# ---------------------------------------------------------------------------


def test_an_exploration_item_is_generated_exactly_like_any_other(
    seeded, db_conn, background, tmp_path
):
    """
    REQ-012 awareness, asserted behaviourally rather than by grepping for a
    column name. The exploration floor is Phase 5's; a generation stage that
    quietly skipped exploration items would starve the floor before the code
    that enforces it exists -- and it would do so invisibly, because the
    remaining items all generate fine.
    """
    db_conn.execute(
        "UPDATE content_items SET is_exploration = true WHERE id = %s",
        (seeded["item_id"],),
    )
    port = StagePort(background)
    result = tick(db_conn, seeded, port, tmp_path)
    assert len(result["started"]) == 1
    assert port.submits == 1


def test_without_a_brief_source_a_tick_resumes_but_starts_nothing(
    seeded, db_conn, background, tmp_path
):
    """
    The production default, and it is a real behaviour rather than a stub.

    What a post is ABOUT is Stage 3's output (Phase 5's calendar). A default
    brief here would be this stage inventing creative direction -- deriving a
    scene prompt from whatever prose is nearest -- which is exactly the kind of
    fabrication that is invisible once published. So a tick with no brief source
    polls what is in flight, which is free and correct, and starts nothing.
    """
    port = StagePort(background, busy_polls=1)
    tick(db_conn, seeded, port, tmp_path, n=1)

    result = tick(db_conn, seeded, port, tmp_path, n=2, brief_for=None)
    assert result["started_none_because"] == "no_brief_source"
    assert len(result["resumed"]) == 1
    assert port.submits == 1


def test_one_item_per_tick_by_default(seeded, db_conn, background, tmp_path):
    """
    A tick that starts a batch spends the whole batch before any of it has been
    seen. The queue drains one per tick instead, which is not a stall -- the
    resume pass runs on every tick regardless.
    """
    for _ in range(3):
        db_conn.execute(
            "INSERT INTO content_items (asset_id, kind, status) "
            "VALUES (%s, 'image', 'planned')",
            (seeded["asset_id"],),
        )
    port = StagePort(background)
    result = tick(db_conn, seeded, port, tmp_path)
    assert len(result["started"]) == 1
    assert port.submits == 1


# ---------------------------------------------------------------------------
# 6. The replay record cannot silently lose a field
# ---------------------------------------------------------------------------


def _persisted_context_keywords() -> set[str]:
    """
    The keyword names the PRODUCTION call site hands `_variant_context`.

    Read out of the source with `ast`, because that call is the only place the
    replay record is actually built. Asking `_variant_context` what it echoes
    answers a different question -- it echoes whatever it is handed -- and that
    difference is what made the old check vacuous.
    """
    import ast

    tree = ast.parse(inspect.getsource(pipeline))
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "_variant_context"
        ):
            return {kw.arg for kw in node.keywords if kw.arg}
    raise AssertionError("no _variant_context call site found in generation.pipeline")


def test_the_replay_record_covers_every_content_parameter_of_generate_variant():
    """
    Derived from the signature AND from the real call site.

    A content parameter that nobody persists is silently DROPPED on resume: the
    tick that submitted composites with it and the tick that finished
    composites without it, and both produce a valid image.

    THIS TEST EXISTED AND DID NOT CATCH IT (2026-09-22). `shows_gameplay` was a
    content parameter, was not in `UNPERSISTED_PARAMS`, and was not persisted --
    and the check was green the whole time, because it compared
    `content_params` against `set(_variant_context(**{n: None for n in
    content_params}))`. `_variant_context` echoes whatever keys it is handed, so
    the two sides were the same object described twice. It could not fail.

    Generation is async, so EVERY still goes through resume. The cost was seven
    ginrummysuper posts with a blank magenta rectangle where the game should be,
    one of which reached Instagram and Facebook.

    The fix is to read the actual call site, which is the only thing that
    decides what is persisted.
    """
    params = set(inspect.signature(pipeline.generate_variant).parameters)
    content_params = params - pipeline.UNPERSISTED_PARAMS
    persisted = _persisted_context_keywords() - {"params"}

    assert content_params - persisted == set(), (
        f"generate_variant parameters neither persisted nor exempted: "
        f"{sorted(content_params - persisted)}. Add them to the "
        f"_variant_context call, or to UNPERSISTED_PARAMS with a reason."
    )


def test_shows_gameplay_specifically_survives_a_resume():
    """
    The regression, named rather than left to the general check.

    This one parameter decides whether the phone in the picture shows the real
    game or a flat magenta rectangle, and it is the parameter the general check
    was blind to for as long as it existed.
    """
    assert "shows_gameplay" in _persisted_context_keywords()


def test_the_coverage_check_would_actually_catch_a_dropped_field():
    """
    A test of the test, and the old version of THIS was vacuous too: it planted
    a name into one side of a comparison it had already computed without it, so
    it asserted set arithmetic rather than anything about the check.

    This version drops a real persisted keyword and asserts the check notices.
    """
    params = set(inspect.signature(pipeline.generate_variant).parameters)
    content_params = params - pipeline.UNPERSISTED_PARAMS
    persisted = _persisted_context_keywords() - {"params"}

    victim = "scene_prompt"
    assert victim in persisted, "the test's own premise moved"
    weakened = persisted - {victim}
    assert content_params - weakened == {victim}



def test_the_replay_record_round_trips_through_the_database(
    seeded, db_conn, background, tmp_path
):
    """The record is only useful if it comes back splattable."""
    port = StagePort(background, busy_polls=5)
    tick(db_conn, seeded, port, tmp_path)

    variant_id = pipeline.pending_variants(db_conn, seeded["asset_id"])[0]
    context = pipeline.resume_context(db_conn, variant_id)

    assert context["scene_prompt"] == SCENE
    assert context["headline"] == FakeCopy.hook
    assert context["cta"] == FakeCopy.cta
    assert context["caption"] == FakeCopy.caption
    assert context["platform"] == "instagram"
    # `params` is flattened back into the kwargs, so the vendor passthrough
    # reaches `build_generation_brief` exactly as it did the first time.
    assert context["aspect_ratio"] == "4:5"
    assert "params" not in context


def test_one_undirectable_item_does_not_take_the_whole_tick_down_with_it(
    seeded, db_conn, background, tmp_path, monkeypatch
):
    """
    A brief source that refuses ONE item must not stop the others.

    The live case this was written for: `art_directed_brief` refuses any item
    whose generation lane has no decided model, and Instagram's format
    vocabulary contains `reel` while Facebook's does not.

    `MAX_ITEMS_PER_TICK` is 1 today, which makes an UNCAUGHT refusal worse than
    "the rest of the batch is lost", not better. The refused item would stay at
    `planned`, so `_claimable_items` would hand the same item to the next tick,
    which would abort in the same place -- every fifteen minutes, forever, with
    the queue behind it never advancing by one row. Catching it moves the item
    to `gate_failed`, which is BOTH the operator's record and the thing that
    takes it out of `GENERATION_INPUT_STATUSES` so the queue moves.

    `max_items=2` here so the loop's continuation is asserted directly rather
    than inferred from a second tick. D-40's rule for channels applies to items
    for the same reason: these are independent acts, not one transaction.
    """
    # This test is about the VENDOR lane's refusal. The seeded asset's video
    # is built by the cut lane since 2026-10-04 (`generation.grs_cut`), which
    # never asks for a brief, so it is switched off here to keep the subject.
    monkeypatch.setattr(generation_stage.grs_cut, "cuts", lambda slug, kind: False)
    refused_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video', 'planned') RETURNING id",
        (seeded["asset_id"],),
    ).fetchone()[0]
    db_conn.commit()

    def brief_for(conn, item):
        if item["id"] == refused_id:
            raise generation_stage.GenerationLaneUndecided(
                "no generation model is decided for the 'video' lane"
            )
        return BRIEF

    outcome = tick(
        db_conn,
        seeded,
        StagePort(background),
        tmp_path,
        brief_for=brief_for,
        max_items=2,
    )

    assert [entry["content_item_id"] for entry in outcome["undirected"]] == [
        refused_id
    ], "the refused item is not reported as undirected"
    assert "GenerationLaneUndecided" in outcome["undirected"][0]["why"]
    assert len(outcome["pending"]) + len(outcome["started"]) == 1, (
        "the item that COULD be directed was not started"
    )
    assert (
        db_conn.execute(
            "SELECT status FROM content_items WHERE id = %s", (refused_id,)
        ).fetchone()[0]
        == generation_stage.STATUS_UNDIRECTED
    ), "an undirectable item is not a gate failure and must not read as one"
    assert (
        generation_stage.STATUS_UNDIRECTED
        not in generation_stage.GENERATION_INPUT_STATUSES
    ), "the next tick would hand back the same item forever"


def test_a_spend_cap_refusal_from_the_brief_source_still_ends_the_tick(
    seeded, db_conn, background, tmp_path
):
    """
    The other half, and the one that would be dangerous to get wrong.

    Per-item isolation is right for facts about an item. A spend cap is a fact
    about the ASSET: every remaining item would trip it too, so swallowing it
    per item would turn one refusal into `max_items` refusals and report the
    tick as ordinary work with some items skipped. It propagates.
    """

    def brief_for(conn, item):
        raise spend_guard.SpendCapExceeded(
            seeded["asset_id"], Decimal("312.40"), Decimal("300")
        )

    with pytest.raises(spend_guard.SpendCapExceeded):
        tick(db_conn, seeded, StagePort(background), tmp_path, brief_for=brief_for)


# ---------------------------------------------------------------------------
# 7. Registration
# ---------------------------------------------------------------------------


def test_the_stage_is_registered_and_the_pipeline_is_declared():
    """
    Registered as a PARTIAL carrying the production brief source.

    It was a bare function until the brief source existed, and the difference
    is where the decision lives rather than what runs. `resume_run` calls the
    registered object with `(run_id, stage_id, conn)` and nothing else, so a
    stage whose brief source is not bound at the registry has none at all --
    and `run_generation_stage`'s `brief_for` default stays `None` on purpose,
    which keeps the documented "no brief source, start nothing" path reachable
    for every other caller. Asserting `.func` and the bound keyword separately
    is what tells a future reader that both halves are deliberate.
    """
    registered = state_machine.STAGE_REGISTRY[generation_stage.STAGE_NAME]
    assert registered.func is run_generation_stage
    assert registered.keywords == {"brief_for": generation_stage.art_directed_brief}
    assert state_machine.PIPELINES[generation_stage.PIPELINE_TYPE] == [
        generation_stage.STAGE_NAME
    ]


def test_the_generation_trigger_requires_an_explicit_deliberate_switch(monkeypatch):
    """
    T-03-22: an unattended trigger can spend credits on a cadence nobody set.
    The switch is a config edit, made once and visibly, next to the spend cap.

    THIS TEST USED TO ASSERT THE FLAG WAS CURRENTLY FALSE, and that assertion
    was removed on 2026-09-10 rather than "fixed", because it was testing the
    wrong kind of thing. It read the live `config/invariants.yaml` and required
    `generation_trigger_enabled is False` -- a fact about this checkout's
    DEPLOYMENT STATE, not about the code. It held for as long as the honest
    answer was "nobody has decided yet". The moment an operator made the
    deliberate, visible edit the test's own docstring describes as the correct
    way to turn generation on, the suite went red for doing the right thing.

    A test that fails when the system is used as designed does not protect the
    invariant; it trains people to ignore a red suite, and the next real
    failure arrives in the middle of that noise.

    WHAT REPLACED IT HAS MORE TEETH, NOT LESS. Three properties, all about the
    code and all true whichever way the operator has set the switch:

      1. The scheduler does not register the trigger unless explicitly asked
         (the structural half, and always the load-bearing one).
      2. Asking explicitly does register it -- so the absence in (1) is a
         decision, not a wiring bug.
      3. The key is PRESENT and genuinely boolean. This is the half that keeps
         "deliberate and visible" enforceable: a deleted key or a truthy string
         like "yes" would both be read by `generation_trigger_enabled()`
         without complaint, and neither is an operator visibly deciding.

    "Absent reads as OFF" is the sibling test below and stays there; it is a
    different claim and does not belong in this one.
    """
    from config import settings
    from orchestrator.scheduler import build_scheduler

    # (3) present, and an actual bool -- not absent, not null, not "true".
    raw = settings.load_invariants(refresh=True)
    assert "generation_trigger_enabled" in raw, (
        "the key was deleted; `generation_trigger_enabled()` would read that as "
        "off, which is the safe direction but is not an operator deciding"
    )
    assert isinstance(raw["generation_trigger_enabled"], bool), (
        f"generation_trigger_enabled is {raw['generation_trigger_enabled']!r}, "
        f"not a bool. A truthy string switches unattended spending on while "
        f"reading, to a human scanning the file, like a value nobody set."
    )

    def registered(**kw) -> bool:
        return "trigger:generation" in {
            j.id for j in build_scheduler(register_ops=False, **kw).get_jobs()
        }

    # (1) an explicit False never registers, whatever the config says.
    assert not registered(register_generation=False)

    # (2) an explicit True always does, so (1) is a decision and not a
    #     wiring bug that would look identical.
    assert registered(register_generation=True)

    # (3) THE LOAD-BEARING ONE: left to itself, registration follows the flag
    #     exactly -- in BOTH directions. This is what "the switch is a config
    #     edit" actually means, and it is true whichever way the operator has
    #     currently set it.
    #
    #     BOTH VALUES ARE FORCED rather than read, and that is deliberate.
    #     `assert registered() is settings.generation_trigger_enabled()` looks
    #     equivalent and is not: with the flag currently True, "follows the
    #     flag" and "always registers" produce identical results, so the
    #     assertion would be AMBIENT -- green today for a reason that has
    #     nothing to do with the property, and silently one-sided. That is the
    #     same defect WINDOWS #42 recorded: a test that was green while the
    #     bug it guarded was fully present, because the environment happened to
    #     agree with it. Forcing both values makes it drift-independent.
    for value in (True, False):
        # `orchestrator.scheduler` imports `settings` INSIDE the function, so
        # the patch has to land on the `config.settings` module itself --
        # that is what the function-local import resolves at call time.
        monkeypatch.setattr(
            settings, "generation_trigger_enabled", lambda: value
        )
        assert registered() is value, (
            f"with generation_trigger_enabled()={value}, the default "
            f"registration was {registered()}; the flag is not the switch"
        )


def test_an_absent_flag_reads_as_off_not_as_on(monkeypatch):
    """
    The fail-closed direction for a cadence flag is OFF. A missing key that
    switched unattended spending on would be the inversion `spend_cap_usd`
    refuses to make, wearing different clothes.
    """
    from config import settings

    monkeypatch.setattr(settings, "load_invariants", lambda **kw: {})
    assert settings.generation_trigger_enabled() is False


# ---------------------------------------------------------------------------
# CR-01 -- the generation -> publish seam, against the REAL upload precondition
# ---------------------------------------------------------------------------


class _StorageStub:
    """
    Stands in for `supabase.storage.from_(BUCKET)` and NOTHING else.

    Deliberately not a stand-in for `upload_asset`. The bug this section exists
    for was a recording double that replaced `upload_asset` itself, so the
    assertion pinned the double's contract -- a URL in, a URL out -- while the
    production function's `pathlib.Path(...).is_file()` precondition was never
    reached. Stubbing one layer lower keeps that precondition in the test.
    """

    def __init__(self) -> None:
        self.uploads: list[tuple[str, bytes, dict]] = []

    # -- the supabase client shape `upload_asset` walks --
    @property
    def storage(self):
        return self

    def from_(self, bucket: str):
        self.bucket = bucket
        return self

    def upload(self, *, path, file, file_options):
        self.uploads.append((path, file, file_options))

    def get_public_url(self, key: str) -> str:
        return f"https://stub.invalid/storage/v1/object/public/content-assets/{key}"


def test_the_recorded_asset_path_satisfies_the_real_upload_asset(
    seeded, db_conn, background, tmp_path
):
    r"""
    A generated variant's `asset_path` is publishable by `upload_asset` itself.

    CR-01: `generate_variant` used to write the URL its own injected upload
    returned into `content_variants.asset_path`, while
    `publish/orchestrator._content_ref` reads that column and hands it to
    `publish.upload.upload_asset` as a FILE. Every machine-generated post
    therefore failed at publish with

        UploadRefused: no such asset file: https:/xxxx.supabase.co/...

    -- one slash, because `pathlib.Path` normalised it -- and no hand-made post
    ever did, because `run_submit` writes a real file path into the same column.

    This test crosses the seam with nothing faked between the stage and
    `upload_asset`: the storage CLIENT is stubbed, the upload function is not.
    Put a URL back in that column and this fails on the first branch of
    `upload_asset`'s body.
    """
    from generation import c2pa_embed
    from publish.upload import upload_asset

    port = StagePort(background)
    result = tick(db_conn, seeded, port, tmp_path, n=1)
    assert len(result["started"]) == 1

    content_uuid, asset_path = db_conn.execute(
        "SELECT ci.uuid::text, cv.asset_path "
        "FROM content_items ci JOIN content_variants cv "
        "  ON cv.content_item_id = ci.id AND cv.is_selected "
        "WHERE ci.id = %s",
        (seeded["item_id"],),
    ).fetchone()

    client = _StorageStub()
    url = upload_asset(content_uuid, asset_path, client=client)

    # The bytes that reached storage are the SIGNED bytes, byte for byte.
    assert len(client.uploads) == 1
    key, body, options = client.uploads[0]
    assert body == pathlib.Path(asset_path).read_bytes()
    # D-35: the object key IS the item's uuid, with nothing in between. The old
    # generation-side upload used `{uuid}-v{variant_id}`, so the bytes the
    # platform fetched were never the object the manifest was verified against
    # in process.
    assert key == content_uuid
    assert options["content-type"] == "image/jpeg"
    assert url.endswith(content_uuid)

    # And they still carry the provenance the ordering rule exists to produce.
    assert c2pa_embed.verify_manifest(asset_path)["validation_state"] == "Valid"


def test_generation_leaves_no_public_object_before_approval(
    seeded, db_conn, background, tmp_path, monkeypatch
):
    """
    A refused render must not acquire a permanent public URL.

    `publish/upload.public_url_for` states the licence for D-35's public,
    permanent, unguessable-in-practice URLs plainly: "refused content never gets
    one". The generation-side upload ran unconditionally, BEFORE approval and
    regardless of `is_selected`, so every gate-refused render got one anyway.
    The fix is structural -- generation has no upload seam at all -- and this
    asserts the structural fact rather than a flag: `upload_asset` is never
    reached from a generation tick, not even on the path that produced bytes.
    """
    import publish.upload as upload_module

    calls: list[tuple] = []

    def exploding_upload(*args, **kwargs):
        calls.append((args, kwargs))
        raise AssertionError(
            "generation called the publish path's upload. Bytes reached a "
            "world-readable bucket before an operator approved anything."
        )

    monkeypatch.setattr(upload_module, "upload_asset", exploding_upload)

    port = StagePort(background)
    refused = tick(
        db_conn, seeded, port, tmp_path, n=1, classifier=garbled_classifier
    )

    # TWO, not one, since the bounded stochastic-refusal re-render landed: a
    # garbled render fails a STOCHASTIC gate, so the tick retries once and the
    # retry -- still garbled under the same classifier -- is refused too. Both
    # are gate_failed, and the point of THIS test is untouched by the retry:
    # neither refused variant, original or retry, ever reached the upload seam.
    assert len(refused["gate_failed"]) == 2
    assert calls == []
    # The bytes exist locally and the row points at them, so an operator can
    # still see what the gate refused.
    path = db_conn.execute(
        "SELECT asset_path FROM content_variants WHERE content_item_id = %s",
        (seeded["item_id"],),
    ).fetchone()[0]
    assert pathlib.Path(path).is_file()


# ---------------------------------------------------------------------------
# An asset with no work owes no brand kit
# ---------------------------------------------------------------------------
#
# OBSERVED IN PRODUCTION 2026-09-10, in the first hour after the generation
# trigger was switched on. `uat-brand` -- the Phase 2 UAT fixture asset, which
# has zero rows in any generation-input status and never will -- failed a tick
# with `BrandKitIncomplete: missing ['body_font', 'headline_font', 'logo',
# 'palette']` and paged the operator over Telegram. `ginrummysuper` completed
# in the very same tick. At the 15-minute cadence that is 96 identical pages a
# day about an asset with nothing to generate, and the one alert that matters
# would arrive in the middle of them.
#
# The kit check was not weakened, only moved behind "is there work". The tests
# below pin BOTH halves, because a fix that only proved the quiet case would be
# indistinguishable from having deleted the check.


def _bare_run(db_conn, slug: str):
    """An asset, a generation run and a stage -- and deliberately NO items."""
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, %s, 'mobile gaming', 'active') RETURNING id",
        (slug, slug),
    ).fetchone()[0]
    run_id = state_machine.create_run(
        db_conn, asset_id, generation_stage.PIPELINE_TYPE, [generation_stage.STAGE_NAME]
    )
    stage_id = state_machine.load_stages(db_conn, run_id)[0]["id"]
    return asset_id, run_id, stage_id


def test_an_asset_with_no_work_skips_the_kit_instead_of_dead_lettering(
    clean_b5_tables, clean_ops_tables, db_conn, tmp_path
):
    """
    The production regression. No items, nothing in flight, and a brand-kit
    root that contains nothing at all -- the exact `uat-brand` shape.

    `brand_kit_root` points at an empty directory rather than being stubbed,
    so the kit really would refuse if it were consulted. That is what makes
    this a test about ORDER rather than about a mock.
    """
    _, run_id, stage_id = _bare_run(db_conn, "workless-brand")
    empty_root = tmp_path / "no-kits-here"
    empty_root.mkdir()

    outcome = run_generation_stage(
        run_id,
        stage_id,
        db_conn,
        brief_for=lambda conn, item: BRIEF,
        balance_reader=lambda: Decimal("912.84"),
        brand_kit_root=empty_root,
    )

    assert outcome["skipped_because"] == "no_work"
    assert outcome["started"] == []
    assert outcome["resumed"] == []


def test_a_workless_asset_skips_even_with_no_brief_source(
    clean_b5_tables, clean_ops_tables, db_conn, tmp_path
):
    """
    `brief_for=None` is production's own state today, and it must reach the
    same quiet skip rather than a different code path.

    The distinct `skipped_because` value is the point: "nothing queued" and
    "nothing queued and nothing could have been started anyway" are different
    facts about the system, and collapsing them would hide the missing brief
    source behind an ordinary idle tick.
    """
    _, run_id, stage_id = _bare_run(db_conn, "workless-no-brief")
    empty_root = tmp_path / "still-no-kits"
    empty_root.mkdir()

    outcome = run_generation_stage(
        run_id,
        stage_id,
        db_conn,
        balance_reader=lambda: Decimal("912.84"),
        brand_kit_root=empty_root,
    )

    assert outcome["skipped_because"] == "no_work_and_no_brief_source"


def test_an_asset_WITH_work_still_fails_loudly_on_a_missing_kit(
    clean_b5_tables, clean_ops_tables, db_conn, tmp_path
):
    """
    THE OTHER HALF, and the one that keeps the fix honest.

    Same empty kit root, same everything -- but one planned item. REQ-025 says
    a refusal beats an off-brand render that succeeds, so this must still
    raise. A fix that made the quiet case quiet by removing the check would
    pass the two tests above and fail here.
    """
    asset_id, run_id, stage_id = _bare_run(db_conn, "working-brand")
    db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'planned')",
        (asset_id,),
    )
    empty_root = tmp_path / "empty-kit-root"
    empty_root.mkdir()

    with pytest.raises(BrandKitIncomplete) as caught:
        run_generation_stage(
            run_id,
            stage_id,
            db_conn,
            brief_for=lambda conn, item: BRIEF,
            balance_reader=lambda: Decimal("912.84"),
            brand_kit_root=empty_root,
        )
    assert "working-brand" in str(caught.value)


# ---------------------------------------------------------------------------
# 9. The brief threads what the calendar assigned and what the cut will say
# ---------------------------------------------------------------------------


def test_the_copy_attributes_reach_the_copywriter(
    seeded, db_conn, background, tmp_path
):
    """
    The allocator assigns hook/cta/length per item and Stage 6 credits them
    per post; a copywriter that never hears about them leaves the learning
    loop scoring attributes the caption never obeyed. The stage must hand
    them from the brief to `generate_copy` explicitly.
    """
    briefed = ItemBrief(
        occasion_brief="a calm Sunday afternoon card game",
        scene_prompt=SCENE,
        platform="instagram",
        job_type=JOB_TYPE,
        kind="image",
        hook_type="question",
        cta_type="comment",
        length_bucket="short",
        params={"aspect_ratio": "4:5"},
    )
    seen: list[dict] = []

    def recording_copywriter(conn, **kwargs):
        seen.append(kwargs)
        return FakeCopy()

    port = StagePort(background)
    tick(
        db_conn,
        seeded,
        port,
        tmp_path,
        brief_for=lambda conn, item: briefed,
        copywriter=recording_copywriter,
    )
    assert seen, "the copywriter was never called"
    assert seen[0]["hook_type"] == "question"
    assert seen[0]["cta_type"] == "comment"
    assert seen[0]["length_bucket"] == "short"


def test_the_ugc_copy_note_survives_a_screen_creative(
    seeded, db_conn, background, tmp_path, monkeypatch
):
    """
    A UGC post shows the real screen, so it nearly always takes the creative
    branch -- which used to rebuild the brief from `brief.occasion_brief` and
    drop the note that forbids testimony in a generated person's mouth.
    """
    from generation import gameplay, ugc

    db_conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        "topic_cluster, cta_type, length_bucket, time_block, template_id) "
        "VALUES (%s, 'question', 'feed_image', 'rules_strategy', 'comment', "
        "'short', 'evening', 'ugc')",
        (seeded["item_id"],),
    )
    monkeypatch.setattr(
        gameplay,
        "creative_for",
        lambda item_id, slug: gameplay.Creative(
            path=tmp_path / "screen.png", shows="menu", description="the game's main menu"
        ),
    )
    briefed = dataclasses.replace(BRIEF, shows_gameplay=True)
    seen: list[dict] = []

    def recording_copywriter(conn, **kwargs):
        seen.append(kwargs)
        return FakeCopy()

    tick(
        db_conn,
        seeded,
        StagePort(background),
        tmp_path,
        brief_for=lambda conn, item: briefed,
        copywriter=recording_copywriter,
    )
    assert seen, "the copywriter was never called"
    assert ugc.COPY_NOTE in seen[0]["occasion_brief"]
    assert "ON THE SCREEN IN THIS POST: the game's main menu" in seen[0]["occasion_brief"]


def test_art_directed_brief_threads_attributes_and_caption_lines(monkeypatch):
    """
    `PostBrief` -> `ItemBrief`, field for field: the shot list, the burned
    caption lines the operator approves, and the calendar's copy attributes
    off the `content_attributes` row. Monkeypatched at the two seams because
    the threading -- not the direction call -- is what this holds.
    """
    from types import SimpleNamespace

    from generation.art_direction import PostBrief

    direction = SimpleNamespace(
        platform="instagram",
        format="reel",
        hook_type="question",
        cta_type="comment",
        length_bucket="short",
        story_type="listicle",
        layout_tactic="",
    )
    brief = PostBrief(
        occasion_brief="the moment a run forms",
        scene_prompt="hands fanning cards on a kitchen table, no people",
        aspect_ratio="9:16",
        clip_prompts=("shot one", "shot two", "shot three"),
        caption_lines=("Deal yourself in", "Meld and knock", "Play free today"),
    )
    monkeypatch.setattr(
        generation_stage.art_direction, "load_direction", lambda conn, i: direction
    )
    monkeypatch.setattr(
        generation_stage.art_direction,
        "direct_one_post",
        lambda conn, i, direction=None: brief,
    )

    item_brief = generation_stage.art_directed_brief(None, {"id": 7, "kind": "video"})
    assert item_brief.caption_lines == (
        "Deal yourself in",
        "Meld and knock",
        "Play free today",
    )
    assert item_brief.clip_prompts == ("shot one", "shot two", "shot three")
    assert item_brief.hook_type == "question"
    assert item_brief.cta_type == "comment"
    assert item_brief.length_bucket == "short"
    assert item_brief.story_type == "listicle"


def test_a_video_brief_with_no_caption_lines_is_refused(monkeypatch):
    """
    The lane is silent by default and no voiceover is wired, so the burned
    captions are the only words a sound-off viewer gets. A wordless script is
    refused the way a shot-less one is -- same shape, same reason.
    """
    from types import SimpleNamespace

    from generation.art_direction import DirectionInputMissing, PostBrief

    direction = SimpleNamespace(
        platform="instagram",
        format="reel",
        hook_type=None,
        cta_type=None,
        length_bucket=None,
        story_type=None,
        layout_tactic="",
    )
    brief = PostBrief(
        occasion_brief="the moment a run forms",
        scene_prompt="hands fanning cards, no people",
        aspect_ratio="9:16",
        clip_prompts=("shot one", "shot two", "shot three"),
    )
    monkeypatch.setattr(
        generation_stage.art_direction, "load_direction", lambda conn, i: direction
    )
    monkeypatch.setattr(
        generation_stage.art_direction,
        "direct_one_post",
        lambda conn, i, direction=None: brief,
    )
    with pytest.raises(DirectionInputMissing, match="caption lines"):
        generation_stage.art_directed_brief(None, {"id": 7, "kind": "video"})

# ---------------------------------------------------------------------------
# cta_type=none must not composite the copywriter's note (2026-09-18)
# ---------------------------------------------------------------------------


class _AttrConn:
    def __init__(self, cta_type, *, missing=False, raises=False):
        self._v, self._missing, self._raises = cta_type, missing, raises

    def execute(self, *_a, **_k):
        if self._raises:
            raise RuntimeError("db down")
        row = None if self._missing else (self._v,)

        class _Cur:
            def fetchone(self_inner):
                return row

        return _Cur()


NOTE = "No ask here. Just the expectation, set plainly."


def test_cta_type_none_composites_nothing():
    """
    MEASURED on ClickBid item 71. The calendar said `cta_type: none`; the
    copywriter still had to fill a required `cta` field, so it wrote a note
    ABOUT the absence -- and compositing rendered that note onto the creative as
    a second text plate. It appears nowhere in the caption, so the compliance
    filter, the approval preview and any human reading the caption would all
    have missed it.
    """
    from orchestrator.stages.generation_stage import _cta_for_composite

    assert _cta_for_composite(_AttrConn("none"), 71, NOTE) is None
    assert _cta_for_composite(_AttrConn(""), 71, NOTE) is None
    assert _cta_for_composite(_AttrConn(None), 71, NOTE) is None


def test_a_real_cta_type_still_composites():
    from orchestrator.stages.generation_stage import _cta_for_composite

    assert _cta_for_composite(_AttrConn("link_in_bio"), 73, "Link in bio") == "Link in bio"


def test_a_missing_attribute_row_fails_OPEN():
    """
    The failure being guarded against is a NOTE on a creative, not a missing
    CTA. Inverting that trade would let a bookkeeping gap delete real copy.
    """
    from orchestrator.stages.generation_stage import _cta_for_composite

    assert _cta_for_composite(_AttrConn(None, missing=True), 1, "Link in bio") == "Link in bio"
    assert _cta_for_composite(_AttrConn(None, raises=True), 1, "Link in bio") == "Link in bio"


def test_the_call_site_uses_the_guard_not_the_raw_field():
    """TRIPWIRE: the defect is the spelling of one argument."""
    import pathlib as _p

    src = (_p.Path("orchestrator/stages/generation_stage.py")).read_text(encoding="utf-8")
    code = chr(10).join(
        l for l in src.splitlines() if not l.lstrip().startswith("#")
    )
    assert "cta=copy_set.cta," not in code
    assert "_cta_for_composite(conn, item[" in code


def test_a_gin_rummy_video_is_built_by_the_cut_lane_not_the_vendor(
    seeded, db_conn, background, tmp_path, monkeypatch
):
    """
    Operator 2026-10-04: every Gin Rummy Super video follows the hook ->
    gameplay -> QR end card guide (`generation.grs_cut`). The item must reach
    `generate_cut_variant` with ITS plan and ITS OWN per-post link (the QR is
    drawn from it), the copywriter must be briefed with the guide's caption
    rules, and no art-direction brief is asked for.
    """
    from generation import grs_cut

    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video', 'planned') RETURNING id",
        (seeded["asset_id"],),
    ).fetchone()[0]
    db_conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        "topic_cluster, cta_type, length_bucket, time_block, template_id) "
        "VALUES (%s, 'shock_reaction', 'reel', 'rules_strategy', 'profile_link', "
        "'medium', 'evening', 'B1:H01:0')",
        (item_id,),
    )
    db_conn.commit()
    uuid = db_conn.execute(
        "SELECT uuid::text FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()[0]

    planned = {}

    class StubPlan:
        key = "B1:H01:0"

        def describe(self):
            return "STUB PLAN DESCRIPTION"

    def fake_plan_for(iid, slug, fmt, template):
        planned.update(iid=iid, fmt=fmt, template=template)
        return StubPlan()

    called = {}

    def fake_cut(conn, **kwargs):
        called.update(kwargs)
        raise RuntimeError("stub renderer")

    briefs = []

    def recording_copywriter(conn, **kwargs):
        briefs.append(kwargs["occasion_brief"])
        return fake_copywriter(conn, **kwargs)

    def no_brief(conn, item):
        assert item["id"] != item_id, "the cut lane must not ask for a brief"
        return BRIEF

    monkeypatch.setattr(grs_cut, "plan_for", fake_plan_for)
    monkeypatch.setattr(pipeline, "generate_cut_variant", fake_cut)

    outcome = tick(
        db_conn, seeded, StagePort(background), tmp_path,
        brief_for=no_brief, copywriter=recording_copywriter, max_items=2,
    )

    assert planned == {"iid": item_id, "fmt": "reel", "template": "B1:H01:0"}
    assert called["content_item_id"] == item_id
    assert called["attribution_url"].endswith(f"pcrid={uuid}")
    assert any("STUB PLAN DESCRIPTION" in b and "Free to play" in b for b in briefs)
    failed = [e for e in outcome["unresumable"] if e["content_item_id"] == item_id]
    assert failed and failed[0]["reason"] == "cut_failed"


def test_a_refused_cut_brief_fails_its_item_not_the_tick(
    seeded, db_conn, background, tmp_path, monkeypatch
):
    """
    Measured 2026-10-06: an OccasionBriefRefused escaping `_build_cut_item`
    failed the whole stage every 30 minutes for a day and a half, the same
    item at the head of the queue each time. It must land as that item's
    `gate_failed` and the tick must go on.
    """
    from generation import grs_cut
    from generation.copy import OccasionBriefRefused

    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video', 'planned') RETURNING id",
        (seeded["asset_id"],),
    ).fetchone()[0]
    db_conn.commit()

    class StubPlan:
        key = "B1:H01:0"

        def describe(self):
            return "stub"

    monkeypatch.setattr(grs_cut, "plan_for", lambda *a, **k: StubPlan())

    def refusing_copywriter(conn, **kwargs):
        if "stub" in kwargs["occasion_brief"]:
            raise OccasionBriefRefused("names a blocked term", term="x", matched="x")
        return fake_copywriter(conn, **kwargs)

    outcome = tick(
        db_conn, seeded, StagePort(background), tmp_path,
        copywriter=refusing_copywriter, max_items=2,
    )
    assert [e["content_item_id"] for e in outcome["gate_failed"]] == [item_id]
    assert db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()[0] == "gate_failed"


def test_a_failed_cut_leaves_no_job_for_the_next_tick_to_reenter(
    seeded, db_conn, background, tmp_path, monkeypatch
):
    """
    Measured 2026-10-06/07: a cut that raised after inserting its variant left
    the job `running`, the next tick re-entered it as pending and filed a SECOND
    dead letter (`no_variant_context`) for the one failure -- the doubled count
    paused the brand. The failed item's local job must be closed with the reason.
    """
    from generation import grs_cut

    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video', 'planned') RETURNING id",
        (seeded["asset_id"],),
    ).fetchone()[0]
    db_conn.commit()

    class StubPlan:
        key = "B1:H01:0"

        def describe(self):
            return "stub plan"

    def half_made_cut(conn, *, content_item_id, **_):
        vid = conn.execute(
            "INSERT INTO content_variants (content_item_id, label, qa_json, is_selected) "
            "VALUES (%s, 'B1:H01:0', '{}', false) RETURNING id",
            (content_item_id,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO generation_jobs (variant_id, provider, model, request_json, status, started_at) "
            "VALUES (%s, %s, 'grs_cut', '{}', 'running', now())",
            (vid, pipeline.LOCAL_PROVIDER),
        )
        raise RuntimeError("a gate call came back empty")

    monkeypatch.setattr(grs_cut, "plan_for", lambda *a, **k: StubPlan())
    monkeypatch.setattr(pipeline, "generate_cut_variant", half_made_cut)

    tick(db_conn, seeded, StagePort(background), tmp_path, max_items=2)

    status, error = db_conn.execute(
        "SELECT g.status, g.error FROM generation_jobs g JOIN content_variants v "
        "ON v.id = g.variant_id WHERE v.content_item_id = %s",
        (item_id,),
    ).fetchone()
    assert status == "failed" and "came back empty" in error
    assert pipeline.pending_variants(db_conn, seeded["asset_id"]) == []


def test_a_text_render_brief_refusal_fails_one_item_and_the_tick_goes_on(
    seeded, db_conn, background, tmp_path
):
    """
    2026-11-22: a Blitzmate scene prompt said "written text"; REQ-025's guard
    refused it (correctly) inside generate_variant, and the exception killed the
    whole generate stage. One item's wording -> one item's terminal status, plus
    a dead letter the Art Director reads back as a lesson.
    """
    from generation.briefs import GenerationBriefRefused

    other_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'planned') RETURNING id",
        (seeded["asset_id"],),
    ).fetchone()[0]
    db_conn.commit()

    def generator(conn, **kwargs):
        if kwargs.get("content_item_id") == seeded["item_id"]:
            raise GenerationBriefRefused("text-render instruction", marker="written text")
        return pipeline.generate_variant(conn, **kwargs)

    outcome = tick(
        db_conn, seeded, StagePort(background), tmp_path,
        generator=generator, max_items=2,
    )

    assert [e["content_item_id"] for e in outcome["gate_failed"]] == [seeded["item_id"]]
    assert db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (other_id,)
    ).fetchone()[0] != "planned", "the second item must still be built"
    payload = db_conn.execute(
        "SELECT error_payload FROM dead_letter WHERE stage_id = %s ORDER BY id DESC LIMIT 1",
        (seeded["stage_id"],),
    ).fetchone()[0]
    payload = json.loads(payload) if isinstance(payload, str) else payload
    assert payload["error"].startswith("GenerationBriefRefused")


@pytest.mark.parametrize(
    "provider,expected_status,expected_reason",
    [
        ("local", "generation_failed", "local_render_interrupted"),
        ("higgsfield", "needs_reconciliation", "no_variant_context"),
    ],
)
def test_an_interrupted_local_render_ends_regenerable_not_stranded(
    seeded, db_conn, background, tmp_path, provider, expected_status, expected_reason
):
    """
    2026-11-22: a restart killed a grs_video_builder render mid-way; the next
    tick found its 'running' local job with no variant_context and parked the
    item as needs_reconciliation -- non-terminal, so ops.regenerate refused it,
    though a local render has no vendor to reconcile and cost nothing. A paid
    provider's orphan still needs reconciling and keeps that status.
    """
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video', 'planned') RETURNING id",
        (seeded["asset_id"],),
    ).fetchone()[0]
    vid = db_conn.execute(
        "INSERT INTO content_variants (content_item_id, label, qa_json, is_selected) "
        "VALUES (%s, 'B1:H01:0', '{}', false) RETURNING id",
        (item_id,),
    ).fetchone()[0]
    db_conn.execute(
        "INSERT INTO generation_jobs (variant_id, provider, model, request_json, status, started_at) "
        "VALUES (%s, %s, 'grs_video_builder', '{}', 'running', now())",
        (vid, provider),
    )
    db_conn.commit()

    outcome = tick(db_conn, seeded, StagePort(background), tmp_path, max_items=0)

    parked = [u for u in outcome["unresumable"] if u["variant_id"] == vid]
    assert [u["reason"] for u in parked] == [expected_reason]
    assert db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()[0] == expected_status


# ---------------------------------------------------------------------------
# The template lane (operator 2026-10-06): Gin Rummy Super images alternate
# between drawn templates; the old concept is one capped template among them.
# ---------------------------------------------------------------------------


def _attrs(db_conn, item_id, fmt="single_image"):
    db_conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        "topic_cluster, cta_type, length_bucket, time_block) VALUES "
        "(%s, 'question', %s, 'rules_strategy', 'answer_in_comments', 'short', 'evening')",
        (item_id, fmt),
    )
    db_conn.commit()


def test_a_gin_rummy_image_is_built_from_a_template_and_the_choice_is_recorded(
    seeded, db_conn, background, tmp_path, monkeypatch
):
    from generation import grs_image_lane

    monkeypatch.setattr(generation_stage.grs_image_lane, "handles", lambda slug, kind: kind == "image")
    monkeypatch.setattr(grs_image_lane, "choose", lambda conn, **kw: ("two_option", "sort"))
    _attrs(db_conn, seeded["item_id"])
    called, briefs = {}, []

    def fake_template(conn, **kwargs):
        called.update(kwargs)
        raise RuntimeError("stub renderer")

    def recording_copywriter(conn, **kwargs):
        briefs.append(kwargs["occasion_brief"])
        return fake_copywriter(conn, **kwargs)

    def no_brief(conn, item):
        raise AssertionError("a drawn template must not ask the Art Director")

    monkeypatch.setattr(pipeline, "generate_template_variant", fake_template)
    from generation.brand_kit import load_brand_kit

    outcome = tick(db_conn, seeded, StagePort(background), tmp_path,
                   brief_for=no_brief, copywriter=recording_copywriter,
                   brand_kit=load_brand_kit("ginrummysuper"))

    assert called, {k: v for k, v in outcome.items() if v}
    assert called["content_item_id"] == seeded["item_id"]
    assert called["built"].template == "two_option" and called["built"].key == "sort"
    assert any("By suit" in b and "the comments are the point" in b for b in briefs)
    tid = db_conn.execute(
        "SELECT template_id FROM content_attributes WHERE content_item_id = %s",
        (seeded["item_id"],),
    ).fetchone()[0]
    assert tid == "tpl:two_option:sort", "the choice is written before anything renders"
    assert [e["reason"] for e in outcome["unresumable"]] == ["template_failed"]


def test_a_template_item_with_no_attributes_row_is_refused_not_rendered(
    seeded, db_conn, background, tmp_path, monkeypatch
):
    """
    E4, 2026-10-16: ten items seeded with no `content_attributes` row. The
    lane's `UPDATE content_attributes SET template_id` matched nothing, the
    posts rendered anyway, and every one was refused at publish time by
    `publish/guard.AttributesNotSet` -- three days of slots lost, no alarm at
    generation. The lane may not write the row itself (REQ-021: attributes are
    chosen at planning, never repaired later), so it refuses the item instead.
    """
    from generation import grs_image_lane

    monkeypatch.setattr(generation_stage.grs_image_lane, "handles", lambda slug, kind: kind == "image")
    monkeypatch.setattr(grs_image_lane, "choose", lambda conn, **kw: ("two_option", "sort"))
    rendered = []
    monkeypatch.setattr(pipeline, "generate_template_variant",
                        lambda *a, **k: rendered.append(k) or (_ for _ in ()).throw(RuntimeError("rendered")))
    from generation.brand_kit import load_brand_kit

    outcome = tick(db_conn, seeded, StagePort(background), tmp_path,
                   brand_kit=load_brand_kit("ginrummysuper"))

    assert rendered == [], "an item the publish guard will refuse must not be rendered"
    assert [e["content_item_id"] for e in outcome["undirected"]] == [seeded["item_id"]]
    assert "content_attributes" in outcome["undirected"][0]["why"]
    assert db_conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (seeded["item_id"],)
    ).fetchone()[0] == generation_stage.STATUS_UNDIRECTED
    assert db_conn.execute(
        "SELECT count(*) FROM content_attributes WHERE content_item_id = %s",
        (seeded["item_id"],),
    ).fetchone()[0] == 0, "the lane must never write the row itself"


def test_the_capped_old_concept_falls_through_to_the_art_directed_lane(
    seeded, db_conn, background, tmp_path, monkeypatch
):
    from generation import grs_image_lane

    monkeypatch.setattr(generation_stage.grs_image_lane, "handles", lambda slug, kind: kind == "image")
    monkeypatch.setattr(grs_image_lane, "choose", lambda conn, **kw: ("phone_in_hand", "vendor"))
    monkeypatch.setattr(pipeline, "generate_template_variant",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("not a drawn template")))
    _attrs(db_conn, seeded["item_id"])
    asked = []

    def brief_for(conn, item):
        asked.append(item["id"])
        return BRIEF

    tick(db_conn, seeded, StagePort(background), tmp_path, brief_for=brief_for)
    assert asked == [seeded["item_id"]]
    assert db_conn.execute(
        "SELECT template_id FROM content_attributes WHERE content_item_id = %s",
        (seeded["item_id"],),
    ).fetchone()[0] == "tpl:phone_in_hand:vendor"


# ---------------------------------------------------------------------------
# The motion lane (operator 2026-10-06): ClickBid video renders through the
# local motion engine; ClickBid images keep the treated lane.
# ---------------------------------------------------------------------------


@pytest.fixture()
def clickbid_seeded(clean_b5_tables, clean_ops_tables, db_conn, monkeypatch):
    """An active ClickBid asset and a generation run, no items yet."""
    # `PAUSED_ASSET_LANES` is keyed by PRODUCTION assets.id; on the test DB the
    # first asset inserted gets id 1 and would inherit Word Match's pause.
    monkeypatch.setattr(generation_stage, "PAUSED_ASSET_LANES", {})
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('clickbid', 'ClickBid', 'rewards', 'active') RETURNING id"
    ).fetchone()[0]
    run_id = state_machine.create_run(
        db_conn, asset_id, generation_stage.PIPELINE_TYPE, [generation_stage.STAGE_NAME]
    )
    stage_id = state_machine.load_stages(db_conn, run_id)[0]["id"]
    db_conn.commit()
    return {"asset_id": asset_id, "run_id": run_id, "stage_id": stage_id}


def _clickbid_item(db_conn, asset_id, kind, fmt):
    item_id, uuid = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, %s, 'planned') RETURNING id, uuid::text",
        (asset_id, kind),
    ).fetchone()
    db_conn.execute(
        "INSERT INTO content_attributes (content_item_id, hook_type, format, "
        "topic_cluster, cta_type, length_bucket, time_block) VALUES "
        "(%s, 'question', %s, 'the_mechanic', 'none', 'short', 'evening')",
        (item_id, fmt),
    )
    db_conn.commit()
    return item_id, uuid


@pytest.mark.parametrize("fmt, story", [("reel", False), ("story_video", True)])
def test_a_clickbid_video_is_built_by_the_motion_lane_not_the_treatment(
    clickbid_seeded, db_conn, background, tmp_path, monkeypatch, fmt, story
):
    """
    Operator 2026-10-06: the motion explainer is "the new format for clickbid
    video posts". The item must reach `generate_motion_variant` with the
    variation the rotation chose -- written to `template_id` BEFORE anything
    renders -- the copywriter must be briefed with what the variation shows
    and the record's caption rules, and neither the Art Director nor the
    treated lane may run. A story gets the variation's 9-12s cut.
    """
    item_id, uuid = _clickbid_item(db_conn, clickbid_seeded["asset_id"], "video", fmt)
    called, briefs = {}, []

    def fake_motion(conn, **kwargs):
        called.update(kwargs)
        raise RuntimeError("stub renderer")

    def recording_copywriter(conn, **kwargs):
        briefs.append(kwargs["occasion_brief"])
        return fake_copywriter(conn, **kwargs)

    def no_brief(conn, item):
        raise AssertionError("the motion lane must not ask the Art Director")

    def no_treatment(*a, **k):
        raise AssertionError("a ClickBid video must not reach the treated lane")

    monkeypatch.setattr(pipeline, "generate_motion_variant", fake_motion)
    monkeypatch.setattr(generation_stage, "_build_treated_item", no_treatment)

    outcome = tick(
        db_conn, clickbid_seeded, StagePort(background), tmp_path,
        brief_for=no_brief, copywriter=recording_copywriter, max_items=2,
    )

    assert called, {k: v for k, v in outcome.items() if v}
    tid = db_conn.execute(
        "SELECT template_id FROM content_attributes WHERE content_item_id = %s",
        (item_id,),
    ).fetchone()[0]
    assert tid == f"mv:{called['variation']['id']}", "the choice is written first"
    assert called["story"] is story
    assert called["content_item_id"] == item_id
    assert called["attribution_url"].endswith(f"utm_content={uuid}")
    assert any(
        "motion-graphics explainer" in b and "never ask anyone to tag" in b for b in briefs
    )
    failed = [e for e in outcome["unresumable"] if e["content_item_id"] == item_id]
    assert failed and failed[0]["reason"] == "motion_failed"


def test_a_refused_motion_brief_fails_its_item_not_the_tick(
    clickbid_seeded, db_conn, background, tmp_path, monkeypatch
):
    from generation.copy import OccasionBriefRefused

    item_id, _ = _clickbid_item(db_conn, clickbid_seeded["asset_id"], "video", "reel")

    def no_render(*a, **k):
        raise AssertionError("a refused caption must not render")

    def refusing(conn, **kwargs):
        raise OccasionBriefRefused("names a blocked term", term="x", matched="x")

    monkeypatch.setattr(pipeline, "generate_motion_variant", no_render)
    outcome = tick(db_conn, clickbid_seeded, StagePort(background), tmp_path,
                   copywriter=refusing, max_items=2)
    assert [e["content_item_id"] for e in outcome["gate_failed"]] == [item_id]


def test_a_clickbid_image_still_goes_to_the_treated_lane(
    clickbid_seeded, db_conn, background, tmp_path, monkeypatch
):
    """The motion lane is video-only: ClickBid images route exactly as before."""
    item_id, _ = _clickbid_item(db_conn, clickbid_seeded["asset_id"], "image", "single_image")
    treated = []

    def record(conn, stage_id, item, outcome, **kwargs):
        treated.append(item["id"])

    def no_render(*a, **k):
        raise AssertionError("an image must not reach the motion lane")

    def no_brief(conn, item):
        raise AssertionError("a treated image must not ask the Art Director")

    monkeypatch.setattr(generation_stage, "_build_treated_item", record)
    monkeypatch.setattr(pipeline, "generate_motion_variant", no_render)
    tick(db_conn, clickbid_seeded, StagePort(background), tmp_path, brief_for=no_brief)
    assert treated == [item_id]


def test_every_copy_catch_site_treats_a_refused_brief_as_one_items_problem():
    """
    2026-11-22: three of six `write_copy` sites caught only CopyGenerationFailed/CopyRefused,
    so an OccasionBriefRefused there failed and dead-lettered the WHOLE generate stage
    (6 Oliver ticks through 2026-11-19). A tripwire, because a seventh site is the likely regression.
    """
    import inspect

    src = inspect.getsource(generation_stage)
    sites = re.findall(r"except \((CopyGenerationFailed, CopyRefused[^)]*)\)", src)
    assert len(sites) >= 6
    assert all("OccasionBriefRefused" in s for s in sites), sites
