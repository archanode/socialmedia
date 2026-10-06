r"""
Two checks about OUTPUT, where the other seventeen are about liveness.

Why this file exists
--------------------
On 2026-09-23 `ops.health` printed "Healthy: no findings" through an eight-hour
generation outage, a post that published a blank phone screen, and a post that
published an invented product UI. It was not broken. Every one of its checks
asks whether the system is STILL MOVING -- stalled runs, silent events, stuck
publishes -- and on that question the answer was honestly yes. The machine ran
perfectly and produced garbage.

  `asset.generation_blocked`
      ginrummysuper entered failure backoff at 00:06 UTC and skipped every tick
      until 08:33. `_cadence_gaps` counts a deliberate skip as evidence the
      cadence is alive -- correct for its question, blind to this one. The
      operator found it by asking why there were no new posts.

  `output.unfilled_key`
      Items 88 and 94 reached Instagram and Facebook as a flat magenta
      rectangle. All six gates passed them; item 91 scored 7 for aesthetics
      with all six of its shots blank. `vision_qa` reports garbled text,
      visible artifacts and warped logos, and an unfilled key is none of those.

THE FIRST VERSION OF THE FIRST CHECK WAS WRONG, and the test for it is below.
It measured "time since this asset last generated anything" and immediately
reported word-match blocked for 95.5h -- on two items created ten minutes
earlier. The intervening days were an asset with nothing to do. A check that
pages about healthy idleness gets muted, and a muted check is worse than none.
"""

from __future__ import annotations

import pathlib

import numpy as np
import pytest
from PIL import Image

from ops import health


def _seed_asset(conn, slug: str) -> int:
    return int(
        conn.execute(
            "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') "
            "RETURNING id",
            (slug, slug),
        ).fetchone()[0]
    )


def _plan_item(conn, asset_id: int, *, hours_ago: float, kind: str = "image") -> int:
    return int(
        conn.execute(
            "INSERT INTO content_items (asset_id, kind, status, created_at) "
            "VALUES (%s, %s, 'planned', now() - make_interval(secs => %s)) "
            "RETURNING id",
            (asset_id, kind, hours_ago * 3600.0),
        ).fetchone()[0]
    )


# --------------------------------------------------------------- blocked ---


def test_work_waiting_with_nothing_produced_is_a_finding(clean_b5_tables):
    """The eight-hour outage, in the shape the operator actually noticed it."""
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, "blocked-asset")
    _plan_item(conn, asset_id, hours_ago=health.ASSET_BLOCKED_HOURS + 2)

    findings = health._asset_generation_blocked(conn)

    assert [f.kind for f in findings] == ["asset.generation_blocked"]
    assert "blocked-asset" in findings[0].subject


def test_work_that_only_just_arrived_is_not_blocked(clean_b5_tables):
    """
    THE FALSE POSITIVE THE FIRST VERSION SHIPPED. Items 103 and 104 were
    created ten minutes before this check first ran and it called the asset
    blocked for 95.5 hours, because it timed from the last JOB rather than from
    the arrival of the work. The clock starts when the work arrives.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, "fresh-work")
    _plan_item(conn, asset_id, hours_ago=0.1)

    assert health._asset_generation_blocked(conn) == []


def test_an_asset_with_nothing_to_do_is_not_blocked(clean_b5_tables):
    """
    An idle asset is not a broken one. Paging about one trains the operator to
    scroll past this check, which is how the 2026-09-14 health check that
    "was the sensor that was missing" ended up paging about healthy work.
    """
    conn = clean_b5_tables
    _seed_asset(conn, "idle-asset")

    assert health._asset_generation_blocked(conn) == []


def test_an_asset_that_has_produced_since_the_work_arrived_is_not_blocked(
    clean_b5_tables,
):
    """
    Old planned work plus recent production is a queue being worked through,
    not a block. The question is whether anything happened AFTER the work
    landed -- not whether the queue is empty.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, "working-asset")
    item_id = _plan_item(conn, asset_id, hours_ago=health.ASSET_BLOCKED_HOURS + 5)
    variant_id = int(
        conn.execute(
            "INSERT INTO content_variants (content_item_id, label) "
            "VALUES (%s, 'v1') RETURNING id",
            (item_id,),
        ).fetchone()[0]
    )
    conn.execute(
        "INSERT INTO generation_jobs (variant_id, provider, model, status, started_at) "
        "VALUES (%s, 'higgsfield', 'nano_banana_pro', 'completed', now())",
        (variant_id,),
    )

    assert health._asset_generation_blocked(conn) == []


# ---------------------------------------------------------- unfilled key ---


def _write_keyed_image(path: pathlib.Path) -> None:
    """A frame with a magenta screen covering far more than the placement floor."""
    frame = np.full((400, 400, 3), (90, 80, 70), dtype=np.uint8)
    frame[100:300, 100:300] = (255, 0, 255)
    Image.fromarray(frame).save(path)


def _write_clean_image(path: pathlib.Path) -> None:
    frame = np.full((400, 400, 3), (90, 80, 70), dtype=np.uint8)
    Image.fromarray(frame).save(path)


def _selected_variant(conn, asset_id: int, path: pathlib.Path) -> int:
    item_id = int(
        conn.execute(
            "INSERT INTO content_items (asset_id, kind, status) "
            "VALUES (%s, 'image', 'generated') RETURNING id",
            (asset_id,),
        ).fetchone()[0]
    )
    return int(
        conn.execute(
            "INSERT INTO content_variants (content_item_id, label, asset_path, "
            "is_selected) VALUES (%s, 'v1', %s, TRUE) RETURNING id",
            (item_id, str(path)),
        ).fetchone()[0]
    )


def test_a_selected_artifact_with_a_raw_key_is_a_finding(clean_b5_tables, tmp_path):
    """
    Items 88 and 94, in the shape that reached two real feeds. No QA gate
    catches this; the whole class was found by opening the file and looking.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, "keyed")
    path = tmp_path / "unfilled.jpg"
    _write_keyed_image(path)
    _selected_variant(conn, asset_id, path)

    findings = health._unfilled_key_in_artifact(conn)

    assert [f.kind for f in findings] == ["output.unfilled_key"]
    assert "unfilled" in findings[0].title or "screen" in findings[0].title


def test_a_properly_filled_artifact_is_not_flagged(clean_b5_tables, tmp_path):
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, "filled")
    path = tmp_path / "filled.jpg"
    _write_clean_image(path)
    _selected_variant(conn, asset_id, path)

    assert health._unfilled_key_in_artifact(conn) == []


def test_a_missing_file_never_pages(clean_b5_tables, tmp_path):
    """
    An artifact that has aged out of a work directory is gone, not broken.
    Paging would turn a cleanup into an incident, every sweep, forever.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, "vanished")
    _selected_variant(conn, asset_id, tmp_path / "never-written.jpg")

    assert health._unfilled_key_in_artifact(conn) == []


def test_the_audit_advances_its_high_water_mark_even_when_clean(
    clean_b5_tables, tmp_path
):
    """
    THE CHECK THAT STOPS THIS GROWING WITHOUT BOUND. Decoding every selected
    image on every ten-minute sweep would re-open artifacts already judged. The
    marker has to advance on a CLEAN sweep too -- otherwise one clean pass
    re-opens everything behind it forever.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, "watermark")
    path = tmp_path / "filled.jpg"
    _write_clean_image(path)
    variant_id = _selected_variant(conn, asset_id, path)

    assert health._unfilled_key_in_artifact(conn) == []

    mark = conn.execute(
        "SELECT max((detail->>'variant_id')::int) FROM events "
        "WHERE category = 'health.output_audited'"
    ).fetchone()[0]
    assert mark is not None and int(mark) >= variant_id

    # Second sweep sees nothing new, so it opens no files at all.
    assert health._unfilled_key_in_artifact(conn) == []


def test_a_keyed_carousel_slide_behind_a_clean_cover_is_a_finding(
    clean_b5_tables, tmp_path
):
    """
    2026-10-06. A carousel's cover is `asset_path`; slides 2..N live only in
    `media_paths`. Slide 2 publishes as visibly as slide 1, so an audit that
    opened only the cover would advance its cursor past a hole it never saw.
    """
    import json as _json

    conn = clean_b5_tables
    asset_id = _seed_asset(conn, "carousel-keyed")
    cover = tmp_path / "slide-1.jpg"
    keyed = tmp_path / "slide-2.jpg"
    _write_clean_image(cover)
    _write_keyed_image(keyed)
    variant_id = _selected_variant(conn, asset_id, cover)
    conn.execute(
        "UPDATE content_variants SET media_paths = %s::jsonb WHERE id = %s",
        (_json.dumps([str(cover), str(keyed)]), variant_id),
    )

    findings = health._unfilled_key_in_artifact(conn)

    assert [f.kind for f in findings] == ["output.unfilled_key"]
    assert str(keyed) in findings[0].body


def test_both_checks_are_registered(clean_b5_tables):
    """
    A check that is written and not registered is a check that does not run --
    and this codebase has shipped that twice.
    """
    assert health._asset_generation_blocked in health.CHECKS
    assert health._unfilled_key_in_artifact in health.CHECKS


def test_a_parked_undirected_item_is_visible(clean_b5_tables):
    """
    THE GAP 3d09c11 OPENED, found within an hour of its refusal first firing.

    That commit refuses a brief which puts a device in shot and directs no
    chroma key -- correct, and it saved ~$1.65 of clips on item 103 at 21:02.
    Its message then claimed "a later tick re-briefs it with a fresh roll".
    Asserted, not verified, and false: `STATUS_UNDIRECTED` is deliberately kept
    out of `GENERATION_INPUT_STATUSES`, so the item PARKS. Nothing re-briefs
    it, no check named the status, and `ops/discard_items.py` was the only tool
    that mentioned it.

    A refusal that silently parks work forever turns a bad post into a missing
    one -- quieter, and therefore worse than the thing it replaced.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, "parked-asset")
    conn.execute(
        "INSERT INTO content_items (asset_id, kind, status, created_at) "
        "VALUES (%s, 'video', 'undirected', now() - make_interval(secs => %s))",
        (asset_id, (health.ASSET_BLOCKED_HOURS + 1) * 3600.0),
    )

    findings = health._asset_generation_blocked(conn)

    assert [f.kind for f in findings] == ["asset.generation_blocked"]
    assert "parked-asset" in findings[0].subject


def test_an_already_declined_item_is_not_flagged_again(clean_b5_tables, tmp_path):
    """
    THE ALERT NOBODY COULD CLEAR. Items 90 and 92 were declined 2026-09-22 at
    14:07 for exactly this defect. The first version of this check paged about
    them at 19:39 the NEXT DAY, because it read `is_selected` on the variant
    and never looked at the item's status. The operator was asked to decline
    two posts that could not be declined -- they were already terminal.

    `ops/deadletter.py` wrote the rule this breaks: "an alert nobody can clear
    is an alert people learn to ignore, which is the same failure mode as a
    pager that repeats."
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn, "already-handled")
    path = tmp_path / "unfilled.jpg"
    _write_keyed_image(path)

    item_id = int(
        conn.execute(
            "INSERT INTO content_items (asset_id, kind, status) "
            "VALUES (%s, 'image', 'declined') RETURNING id",
            (asset_id,),
        ).fetchone()[0]
    )
    conn.execute(
        "INSERT INTO content_variants (content_item_id, label, asset_path, "
        "is_selected) VALUES (%s, 'v1', %s, TRUE)",
        (item_id, str(path)),
    )

    assert health._unfilled_key_in_artifact(conn) == []
