r"""
A render with no placeable phone screen is REFUSED and RE-ROLLED, never looped.

Why this file exists
--------------------
On 2026-09-23 ginrummysuper stopped generating for eight hours and nothing in
the suite went red. `place_gameplay` raised `ScreenNotFound` on item 99's
render, the exception escaped `generate_variant`, the stage wrote a dead letter
-- and the provider job stayed `running`, so the next tick resumed THE SAME
job, re-downloaded THE SAME finished render, and failed on THE SAME pixels.
Every 30 minutes. A deterministic failure against a fixed artifact, retried
forever, which is the shape `dadb786` already found once: no retry can clear it.

`place_gameplay`'s docstring had called that "a condition for re-rolling rather
than for publishing what it drew instead" since it was written. Nothing
implemented the re-roll. These tests assert the three properties that make the
re-roll real, each of which was false that morning:

  1. the refusal is recorded as a stochastic VERDICT, so the bounded re-render
     already built for gate noise picks it up;
  2. the provider jobs are CLOSED, so no later tick can resume them;
  3. the render is never PUBLISHED unplaced -- which is what items 88 and 94
     did on 2026-09-22, to the live feed;
  4. and the refused variant is FINISHED rather than left pending, which the
     first version of this fix got wrong and production caught within hours.

THE THRESHOLD IS NOT THE FIX, and the last test is here to keep it that way.
"""

from __future__ import annotations

from decimal import Decimal

import numpy as np
import pytest
from PIL import Image

from generation import gameplay, pipeline, qa_gates
from orchestrator.stages import generation_stage


class FakeConn:
    """Records executed SQL so the writes can be asserted, and nothing else."""

    def __init__(self) -> None:
        self.statements: list[tuple[str, tuple]] = []

    def execute(self, sql, params=None):  # noqa: D102
        self.statements.append((" ".join(sql.split()), params or ()))
        return self

    def fetchall(self):  # noqa: D102
        return []

    def fetchone(self):  # noqa: D102
        return None


def _refuse(kind: str = "image", exc: Exception | None = None, render_path=None) -> tuple[FakeConn, dict]:
    conn = FakeConn()
    result = pipeline._refuse_unplaceable_screen(
        conn,
        exc or gameplay.ScreenNotFound("no key-coloured screen (#FF00FF)"),
        content_item_id=99,
        variant_id=104,
        generation_job_id=227,
        generation_job_ids=[227],
        clip_credits=[Decimal("2")],
        rate=Decimal("0.033"),
        job_id="eed34dd2",
        job_ids=["eed34dd2"],
        kind=kind,
        credits=Decimal("2"),
        cost_usd=Decimal("0.0660"),
        render_path=render_path,
    )
    return conn, result


@pytest.fixture
def a_render(tmp_path):
    """A real file on disk, because the refusal persists the bytes it names."""
    path = tmp_path / "render.jpg"
    Image.new("RGB", (64, 80), (120, 60, 110)).save(path)
    return path


def test_the_refusal_is_stochastic_so_the_bounded_re_render_takes_it():
    """
    THE PROPERTY THAT WAS MISSING. The retry machinery keys entirely on
    `qa_json`, and an escaping exception produces none -- so an unplaceable
    screen got zero of its four attempts while a garbled headline got all four.
    """
    _, result = _refuse()

    assert result["is_selected"] is False
    assert generation_stage._stochastic_only_failure(result["qa_json"]) is True
    assert qa_gates.GAMEPLAY_SCREEN_KEY in generation_stage.STOCHASTIC_GATES
    # Four tosses on the image lane, which is what makes the re-roll worth
    # doing at all: a still is ~2 credits.
    assert generation_stage._max_stochastic_attempts("image") == 4


def test_the_provider_jobs_are_closed_so_no_tick_can_resume_them():
    """
    THE HALF THAT BREAKS THE LOOP. Leaving `generation_jobs` at `running` is
    precisely what made `pending_variants` pick job 227 up again every tick.
    The cost is recorded as really spent -- the credits were.
    """
    conn, _ = _refuse()
    closed = [s for s in conn.statements if "UPDATE generation_jobs" in s[0]]

    assert len(closed) == 1
    assert "status = 'completed'" in closed[0][0]
    # 2 credits * 0.033 -- the real burn, not zero. 03-06's pricing review sums
    # this column and a refusal is exactly the waste it needs to see.
    assert closed[0][1][0] == Decimal("0.0660")


def test_the_unfilled_key_cannot_publish():
    """
    Items 88 and 94 reached Instagram and Facebook as a flat magenta rectangle.
    An unplaced render must never be publishable.

    WHAT MAKES IT UNPUBLISHABLE IS `is_selected`, not the absence of a path --
    and this test asserted the wrong one of those for about three hours. See
    `test_the_refused_variant_is_FINISHED_not_left_pending_forever` for what
    withholding the path actually caused.
    """
    conn, result = _refuse()
    variant_writes = [s for s in conn.statements if "UPDATE content_variants" in s[0]]

    assert result["is_selected"] is False
    assert result["cover_path"] is None
    assert len(variant_writes) == 1
    assert "is_selected = FALSE" in variant_writes[0][0]
    assert qa_gates.all_passed(result["qa_json"]) is False


@pytest.mark.parametrize(
    "exc",
    [
        gameplay.ScreenNotFound("no key-coloured screen"),
        gameplay.ScreenWrongOrientation("the screen in this render is portrait"),
    ],
)
def test_both_placement_refusals_are_caught(exc):
    """
    Orientation is the one the video lane can still hit: `clip_has_key_screen`
    samples frames for a KEY and says nothing about which way up the phone is,
    so a clip can pass the pre-check and raise at placement anyway.
    """
    _, result = _refuse(exc=exc)
    assert result["is_selected"] is False
    assert type(exc).__name__ in result["qa_json"][qa_gates.GAMEPLAY_SCREEN_KEY]["reason"]


def test_the_key_threshold_is_not_loosened_to_paper_over_this(tmp_path):
    """
    THE FIX THAT WOULD HAVE BEEN WRONG, kept red so nobody tries it later.

    Item 99's screen peaked at a chroma spread of 79 against the required 80 --
    tantalisingly close, and the obvious "fix" is to drop `_MIN_KEY_SPREAD`.
    It must not be dropped: Gin Rummy Super's own UI purple (150, 85, 175) sits
    at a spread of 65, and item 99's screen AVERAGED 62, so there is no cutoff
    that admits the screen and still rejects the game's own branded surfaces.
    A re-roll is the honest response; a wider threshold would start placing
    gameplay onto purple cushions.
    """
    assert gameplay._MIN_KEY_SPREAD == 80

    game_purple = np.full((10, 10, 3), (150, 85, 175), dtype=np.uint8)
    assert not gameplay._key_mask(game_purple).any(), (
        "the game's own UI purple must never read as the key screen"
    )

    # And real magenta still does, under the lighting states the calibration
    # note names -- so the threshold is doing its job, not merely being strict.
    for level in (255, 180, 130):
        lit_key = np.full((10, 10, 3), (level, 0, level), dtype=np.uint8)
        assert gameplay._key_mask(lit_key).all(), f"real magenta at {level} must key"


def test_the_refused_variant_is_FINISHED_not_left_pending_forever(a_render):
    """
    THE BUG THE FIRST VERSION OF THIS FIX SHIPPED, caught in production the
    same morning and kept here so it cannot come back.

    `pending_variants` uses `asset_path IS NULL` as its in-flight test, and
    says why in its own docstring: "a variant that failed its gates is
    FINISHED -- it has bytes, a qa_json and a deliberate is_selected = false.
    Resuming those would re-run the gate models forever on an artifact already
    judged unpublishable, which is a spend loop wearing the costume of a
    retry."

    The first version of `_refuse_unplaceable_screen` wrote `qa_json` and
    `is_selected = FALSE` but left `asset_path` NULL, on the stated reasoning
    that a null path stops the render being published. That reasoning was
    wrong: `is_selected` is what stops publication, and a null path means
    UNFINISHED. So all four of item 99's refused variants stayed in
    `pending_variants`, were re-judged on every tick, and re-dead-lettered --
    four dead letters for one exhausted item, which tripped the backoff gate
    calibrated for three distinct faults.

    The refusal must therefore RECORD A PATH. The render exists and is paid
    for; refusing to publish it is `is_selected`'s job, not the path's.
    """
    conn, result = _refuse(render_path=a_render)
    variant_writes = [s for s in conn.statements if "UPDATE content_variants" in s[0]]

    assert len(variant_writes) == 1
    sql = variant_writes[0][0]
    assert "asset_path = %s" in sql, (
        "the refusal must write asset_path or pending_variants re-queues this "
        "variant on every tick -- the spend loop its docstring warns about"
    )
    assert "is_selected = FALSE" in sql
    assert result["asset_path"] is not None, (
        "a refused variant is FINISHED: it has bytes and a deliberate "
        "is_selected = false"
    )
