"""
A signed artifact must outlive the work directory it was made in.

THE FAILURE THIS FILE EXISTS FOR (live, 2026-09-14 to 2026-09-22)
-----------------------------------------------------------------
`generation/pipeline.py` section 7 has stated the obligation since it was
written: "these bytes must still be on disk when the operator approves ...
Anything that sweeps `work` must exclude the signed artifact or move it
somewhere durable first and store THAT path here." Nothing did.

The sweeper it anticipated was internal. The one that actually ran is Windows
cleaning `C:\\WINDOWS\\TEMP`, which is where `tempfile.mkdtemp` puts every work
dir because the service runs as LocalSystem. Item 30's art was rendered 09-14
for a 09-22 slot; the file was gone when the publisher went to upload it, AFTER
a human had approved the post. Publications 50 and 51 failed with `no such
asset file`, REQ-001 forbids an automatic retry, and every other queued item
had its only copy in the same directory aging 1 to 14 days.

A comment stating an obligation is not a control. These are.
"""

from __future__ import annotations

import pathlib
import tempfile

import pytest

from generation import pipeline


@pytest.mark.real_artifact_stores
def test_the_durable_dir_is_not_inside_the_temp_dir():
    """
    THE WHOLE POINT, and the one assertion that would have failed on 09-14.

    `DURABLE_VARIANT_DIR` living under the system temp root would reproduce the
    defect exactly while looking like a fix -- the copy would succeed, the
    column would hold a new path, and Windows would delete that one too.
    """
    durable = pathlib.Path(pipeline.DURABLE_VARIANT_DIR).resolve()
    temp_root = pathlib.Path(tempfile.gettempdir()).resolve()
    assert temp_root not in durable.parents and durable != temp_root, (
        f"DURABLE_VARIANT_DIR ({durable}) is inside the temp root "
        f"({temp_root}), which is the directory the artifact is being rescued "
        f"FROM"
    )


def test_a_persisted_artifact_leaves_the_work_dir_and_keeps_its_bytes(
    tmp_path, monkeypatch
):
    """
    The copy is byte-exact, because a C2PA signature does not survive a
    re-encode -- and `publish.orchestrator._require_provenance` re-verifies the
    manifest on these exact bytes immediately before upload.
    """
    durable = tmp_path / "durable"
    monkeypatch.setattr(pipeline, "DURABLE_VARIANT_DIR", durable)

    work = tmp_path / "work"
    work.mkdir()
    source = work / "final-abc.jpg"
    payload = b"\xff\xd8\xff\xe0 signed bytes \x00\x01\x02"
    source.write_bytes(payload)

    stored = pipeline._persist_durable(
        None, source, content_item_id=30, variant_id=91, what="asset"
    )

    stored = pathlib.Path(str(stored))
    assert stored.is_file()
    assert stored.read_bytes() == payload
    assert durable in stored.parents, "the artifact did not leave the work dir"
    assert stored.suffix == ".jpg", "the extension must survive; publishers sniff it"
    # The source is COPIED, not moved: the gates already read it and the
    # caller is still mid-function.
    assert source.is_file()


def test_the_stored_name_carries_the_item_and_variant(tmp_path, monkeypatch):
    """
    A human arrives here already knowing both ids -- from a dead letter, a
    failed publication, or a gate verdict. `REJECTED_VARIANT_DIR` names its
    files the same way for the same reason.
    """
    durable = tmp_path / "durable"
    monkeypatch.setattr(pipeline, "DURABLE_VARIANT_DIR", durable)
    source = tmp_path / "final-xyz.mp4"
    source.write_bytes(b"cut")

    stored = pathlib.Path(
        str(
            pipeline._persist_durable(
                None, source, content_item_id=87, variant_id=92, what="asset"
            )
        )
    )
    assert "item87" in stored.name and "variant92" in stored.name


def test_asset_and_cover_do_not_collide(tmp_path, monkeypatch):
    """
    One variant persists two artifacts. Without the `what` discriminator the
    cover would overwrite the asset whenever they share a suffix -- and the
    row would then point at a still frame where the video should be.
    """
    durable = tmp_path / "durable"
    monkeypatch.setattr(pipeline, "DURABLE_VARIANT_DIR", durable)
    asset = tmp_path / "a.jpg"
    asset.write_bytes(b"the asset")
    cover = tmp_path / "b.jpg"
    cover.write_bytes(b"the cover")

    a = pathlib.Path(str(pipeline._persist_durable(
        None, asset, content_item_id=1, variant_id=2, what="asset")))
    c = pathlib.Path(str(pipeline._persist_durable(
        None, cover, content_item_id=1, variant_id=2, what="cover")))

    assert a != c
    assert a.read_bytes() == b"the asset"
    assert c.read_bytes() == b"the cover"


def test_a_failed_copy_falls_back_loudly_rather_than_losing_a_paid_render(
    tmp_path, monkeypatch
):
    """
    The credits are already spent when this runs, so a full disk must not
    destroy the render -- but it must not be SILENT either, because silence is
    what let the original defect run for eight days. The original path comes
    back and an event is written.
    """
    source = tmp_path / "final.jpg"
    source.write_bytes(b"bytes")

    def explode(*_a, **_k):
        raise OSError("no space left on device")

    monkeypatch.setattr(pipeline.shutil, "copy2", explode)
    monkeypatch.setattr(pipeline, "DURABLE_VARIANT_DIR", tmp_path / "durable")

    events: list[tuple] = []
    monkeypatch.setattr(
        pipeline, "_log_event", lambda conn, cat, **d: events.append((cat, d))
    )

    stored = pipeline._persist_durable(
        None, source, content_item_id=30, variant_id=91, what="asset"
    )

    assert pathlib.Path(str(stored)) == source, "the paid render was lost"
    assert events, "a silent fallback is the defect, not the fix"
    assert events[0][0] == "generation.durable_copy_failed"
    assert events[0][1]["content_item_id"] == 30


@pytest.mark.parametrize("missing", [None, "", "C:\\nope\\gone.jpg"])
def test_absent_inputs_pass_through_unchanged(missing, tmp_path, monkeypatch):
    """
    `cover_path` is legitimately None on the still lanes, and a path that no
    longer exists is the very condition this code was written for -- neither
    may raise inside the transaction that records the variant.
    """
    monkeypatch.setattr(pipeline, "DURABLE_VARIANT_DIR", tmp_path / "durable")
    assert pipeline._persist_durable(
        None, missing, content_item_id=1, variant_id=1, what="asset"
    ) == missing
