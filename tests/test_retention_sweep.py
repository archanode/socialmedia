"""
The monthly retention sweep (ops/backup.retention_sweep_job, 2026-09-11).

The properties worth a standing regression, per sweep:

  events  -- age alone is not enough to be deleted: the publish/spend
             forensic categories survive at ANY age, because "was this
             double-posted / why was this refused" must stay answerable for
             the life of the post.
  tracer  -- only tracer runs, only terminal ones, and never a stage that a
             dead_letter row still points at.
  media   -- FILES are unlinked, DB rows are untouched, and nothing that
             is not a plain file is ever removed.
"""

from __future__ import annotations

import pytest

from ops import backup
from orchestrator.state_machine import create_run


def _old_event(conn, category: str, days: int) -> int:
    return conn.execute(
        "INSERT INTO events (category, detail, ts) "
        "VALUES (%s, '{}', now() - make_interval(days => %s)) RETURNING id",
        (category, days),
    ).fetchone()[0]


# ---------------------------------------------------------------------------
# Events
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_old_ordinary_events_go_and_forensic_ones_stay(clean_ops_tables):
    conn = clean_ops_tables
    old = backup.EVENT_RETENTION_DAYS + 10
    doomed = _old_event(conn, "tracer.collected", old)
    kept_spend = _old_event(conn, "spend.refused", old)
    kept_publish = _old_event(conn, "publish.tick", old)
    kept_intent = _old_event(conn, "intent.begin", old)
    recent = _old_event(conn, "tracer.collected", 1)

    removed = backup.sweep_events(conn)

    survivors = {
        r[0] for r in conn.execute("SELECT id FROM events").fetchall()
    }
    assert removed >= 1
    assert doomed not in survivors
    assert {kept_spend, kept_publish, kept_intent, recent} <= survivors


# ---------------------------------------------------------------------------
# Tracer runs
# ---------------------------------------------------------------------------


def _aged_tracer_run(conn, *, status: str, days: int) -> int:
    run_id = create_run(conn, None, "tracer", ["collect"])
    conn.execute(
        "UPDATE pipeline_runs SET status = %s, "
        "started_at = now() - make_interval(days => %s) WHERE id = %s",
        (status, days, run_id),
    )
    conn.execute(
        "UPDATE pipeline_stages SET status = 'completed' WHERE run_id = %s",
        (run_id,),
    )
    return run_id


@pytest.mark.slow
def test_old_completed_tracer_runs_are_swept(clean_ops_tables):
    conn = clean_ops_tables
    doomed = _aged_tracer_run(
        conn, status="completed", days=backup.TRACER_RUN_RETENTION_DAYS + 1
    )

    result = backup.sweep_tracer_runs(conn)

    assert result["runs"] == 1 and result["stages"] == 1
    assert (
        conn.execute(
            "SELECT count(*) FROM pipeline_runs WHERE id = %s", (doomed,)
        ).fetchone()[0]
        == 0
    )


@pytest.mark.slow
def test_recent_active_and_non_tracer_runs_survive(clean_ops_tables):
    conn = clean_ops_tables
    recent = _aged_tracer_run(conn, status="completed", days=1)
    # An old but still-ACTIVE run is the resume machinery's, not the janitor's.
    wedged = _aged_tracer_run(
        conn, status="interrupted", days=backup.TRACER_RUN_RETENTION_DAYS + 5
    )
    other = create_run(conn, None, "generation", ["generation_tick"])
    conn.execute(
        "UPDATE pipeline_runs SET status = 'completed', "
        "started_at = now() - make_interval(days => %s) WHERE id = %s",
        (backup.TRACER_RUN_RETENTION_DAYS + 5, other),
    )

    backup.sweep_tracer_runs(conn)

    survivors = {
        r[0] for r in conn.execute("SELECT id FROM pipeline_runs").fetchall()
    }
    assert {recent, wedged, other} <= survivors


@pytest.mark.slow
def test_a_dead_lettered_tracer_stage_pins_its_run(clean_ops_tables):
    conn = clean_ops_tables
    run_id = _aged_tracer_run(
        conn, status="failed", days=backup.TRACER_RUN_RETENTION_DAYS + 1
    )
    stage_id = conn.execute(
        "SELECT id FROM pipeline_stages WHERE run_id = %s", (run_id,)
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO dead_letter (stage_id, error_payload) VALUES (%s, '{}')",
        (stage_id,),
    )

    result = backup.sweep_tracer_runs(conn)

    assert result["stages"] == 0 and result["runs"] == 0
    assert (
        conn.execute(
            "SELECT count(*) FROM pipeline_runs WHERE id = %s", (run_id,)
        ).fetchone()[0]
        == 1
    ), "an unresolved failure's forensics outlive housekeeping"


# ---------------------------------------------------------------------------
# Media files
# ---------------------------------------------------------------------------


def _seed_variant_with_file(conn, tmp_path, *, days_old: int, name: str):
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, 'x', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET name = 'x' RETURNING id",
        (f"sweeptest",),
    ).fetchone()[0]
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status, created_at) "
        "VALUES (%s, 'image', 'published', now() - make_interval(days => %s)) "
        "RETURNING id",
        (asset_id, days_old),
    ).fetchone()[0]
    media = tmp_path / name
    media.write_bytes(b"rendered bytes")
    conn.execute(
        "INSERT INTO content_variants (content_item_id, label, asset_path) "
        "VALUES (%s, 'A', %s)",
        (item_id, str(media)),
    )
    return media


@pytest.mark.slow
def test_old_media_files_are_unlinked_and_rows_kept(clean_b5_tables, tmp_path):
    conn = clean_b5_tables
    old_file = _seed_variant_with_file(
        conn, tmp_path, days_old=backup.MEDIA_FILE_RETENTION_DAYS + 1, name="old.mp4"
    )
    fresh_file = _seed_variant_with_file(
        conn, tmp_path, days_old=1, name="fresh.mp4"
    )

    result = backup.sweep_variant_media(conn)

    assert result["files_removed"] == 1
    assert not old_file.exists()
    assert fresh_file.exists(), "inside the retention window; obligation stands"
    # Rows survive in full -- the sweep touches FILES, never records.
    rows = conn.execute(
        "SELECT count(*) FROM content_variants WHERE asset_path IS NOT NULL"
    ).fetchone()[0]
    assert rows == 2


@pytest.mark.slow
def test_a_carousels_slides_are_swept_with_its_cover(clean_b5_tables, tmp_path):
    """
    2026-10-06. Slides 2..N exist only in `media_paths` (migration 036). A sweep
    that read `asset_path` alone would leave them on disk forever; slide 1 IS
    `asset_path`, so it is unlinked once and counted once.
    """
    import json as _json

    conn = clean_b5_tables
    cover = _seed_variant_with_file(
        conn, tmp_path, days_old=backup.MEDIA_FILE_RETENTION_DAYS + 1, name="s1.jpg"
    )
    slides = [cover]
    for name in ("s2.jpg", "s3.jpg"):
        slide = tmp_path / name
        slide.write_bytes(b"slide bytes")
        slides.append(slide)
    conn.execute(
        "UPDATE content_variants SET media_paths = %s::jsonb WHERE asset_path = %s",
        (_json.dumps([str(s) for s in slides]), str(cover)),
    )

    result = backup.sweep_variant_media(conn)

    assert result["files_removed"] == 3
    assert result["files_failed"] == 0
    assert not any(s.exists() for s in slides)


@pytest.mark.slow
def test_a_missing_file_is_already_gone_not_an_error(clean_b5_tables, tmp_path):
    conn = clean_b5_tables
    media = _seed_variant_with_file(
        conn, tmp_path, days_old=backup.MEDIA_FILE_RETENTION_DAYS + 1, name="gone.mp4"
    )
    media.unlink()

    result = backup.sweep_variant_media(conn)

    assert result["files_removed"] == 0
    assert result["files_failed"] == 0


# ---------------------------------------------------------------------------
# The job wrapper
# ---------------------------------------------------------------------------


@pytest.mark.slow
def test_the_job_records_its_summary_and_survives_a_broken_sweep(
    clean_ops_tables, monkeypatch
):
    conn = clean_ops_tables

    def _broken(_conn):
        raise RuntimeError("one sweep dying must not silence the others")

    monkeypatch.setattr(backup, "sweep_variant_media", _broken)

    summary = backup.retention_sweep_job()

    assert summary is not None
    assert "failed" in str(summary["media"])
    assert isinstance(summary["events_removed"], int)
    marker = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'retention.swept'"
    ).fetchone()[0]
    assert marker == 1
