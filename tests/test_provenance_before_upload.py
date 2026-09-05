r"""
T-03-26: the signed artifact is re-verified immediately before it is uploaded.

The window, and why signing does not close it
-----------------------------------------------
`c2pa_embed.embed_manifest` proves the bytes were valid AT SIGNING TIME, IN THAT
PROCESS. What `content_variants.asset_path` then records is a path into a
`tempfile.mkdtemp` work dir that has to survive until the operator approves --
hours later, in a different process, on a machine Windows Update may have
rebooted in between. `publish.upload.upload_asset` checked `source.is_file()`
and nothing else.

So a file substituted in that window uploaded clean, and nothing could have
detected it even in principle: `generation_jobs.request_json` records the PROMPT
digest (`digest_prompt`), never an artifact digest, so there was no recorded
fact about the bytes to compare anything against.

Severity, honestly: MEDIUM. Exploiting it needs local write access to the work
dir, which buys an attacker worse things than swapping a JPEG. What makes one
function call worth it is that the same call also closes truncation, accidental
re-encode, and -- the live one -- a future WR-10 work-dir cleanup that sweeps the
signed artifact. `generation/pipeline.py` currently states that obligation in a
COMMENT, and a comment is not a control.

What this file pins
--------------------
1. A tampered artifact never reaches the uploader, and the item fails.
2. A hand-made post -- no C2PA, correctly, because a human's JPEG is not
   AI-generated -- is NOT refused. This is the reason the check does not live in
   `upload_asset`, which is also `ops/submit.run_submit`'s uploader.
3. The restated accepted-state set agrees with the signer's.
4. The check runs BEFORE the upload, not after, observed at the seam.
"""

from __future__ import annotations

import pathlib

import pytest
from PIL import Image

from connectors.fakes.fake_zernio import FakeZernioPublisher
from generation import c2pa_embed
from publish import orchestrator
from publish.orchestrator import (
    ACCEPTED_VALIDATION_STATES,
    ChannelTarget,
    publish_item,
)

from ops.submit import build_post_info
from tests.conftest import seed_content_attributes

pytestmark = pytest.mark.usefixtures("clean_b5_tables")


# ---------------------------------------------------------------------------
# The rule, and the one it is a copy of
# ---------------------------------------------------------------------------


def test_the_accepted_states_agree_with_the_signer():
    """
    `publish/orchestrator.ACCEPTED_VALIDATION_STATES` restates
    `generation/c2pa_embed.VALID_STATES` rather than importing it, for the reason
    `generation/compliance.py` restates the disclosure marker: the layer doing
    the checking must not take its RULE from the layer being checked.

    A restatement with no drift test is just a copy, so this is the control that
    makes the restatement legitimate rather than sloppy.
    """
    assert ACCEPTED_VALIDATION_STATES == c2pa_embed.VALID_STATES


# ---------------------------------------------------------------------------
# Fixtures: a signed artifact, and the DB rows the publish path reads
# ---------------------------------------------------------------------------


@pytest.fixture(scope="module")
def signing_dir(tmp_path_factory) -> pathlib.Path:
    """A throwaway signer. Never the machine store -- `test_c2pa_embed.py`'s
    isolation argument, unchanged."""
    return tmp_path_factory.mktemp("c2pa-signer")


@pytest.fixture()
def signed_asset(tmp_path, signing_dir) -> pathlib.Path:
    raw = tmp_path / "composite.jpg"
    Image.new("RGB", (1080, 1350), (28, 64, 44)).save(raw, quality=92)
    return c2pa_embed.embed_manifest(
        raw,
        tmp_path / "final-job-0.jpg",
        model="text2image_soul_v2",
        prompt_digest=c2pa_embed.digest_prompt("a card table still life"),
        signing_dir=signing_dir,
    )


_SLUG_SEQ = iter(range(1, 10_000))


def _next_slug() -> int:
    """`assets.slug` is UNIQUE and several tests here seed two items."""
    return next(_SLUG_SEQ)


def _seed(db_conn, asset_path, *, with_lineage: bool) -> int:
    """One item with one selected variant, with or without D-50 lineage."""
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, 'Gin Rummy Super', 'mobile gaming', 'active') "
        "RETURNING id",
        (f"provenance-{_next_slug()}",),
    ).fetchone()[0]
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'generated') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    # REQ-021 (plan 05-03): the publish guard refuses an item with no
    # content_attributes row, which would refuse every item here before the
    # provenance check this file is about ever ran.
    seed_content_attributes(db_conn, item_id)
    variant_id = db_conn.execute(
        "INSERT INTO content_variants "
        "(content_item_id, label, asset_path, caption_text, is_selected) "
        "VALUES (%s, 'v1', %s, 'a caption. Made with AI.', true) RETURNING id",
        (item_id, str(asset_path)),
    ).fetchone()[0]
    if with_lineage:
        job_id = db_conn.execute(
            "INSERT INTO generation_jobs (variant_id, provider, model, status) "
            "VALUES (%s, 'higgsfield', 'text2image_soul_v2', 'completed') "
            "RETURNING id",
            (variant_id,),
        ).fetchone()[0]
        db_conn.execute(
            "UPDATE content_variants SET generation_job_id = %s WHERE id = %s",
            (job_id, variant_id),
        )
    channel_id = db_conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, 'instagram', %s, 'active') RETURNING id",
        (asset_id, f"@prov_{_next_slug()}"),
    ).fetchone()[0]
    db_conn.execute(
        "INSERT INTO accounts (channel_id, credential_ref, status) "
        "VALUES (%s, 'zernio-acct', 'active')",
        (channel_id,),
    )
    return item_id, channel_id


class RecordingUpload:
    """The injected upload seam (D-36). Records; never called on a refusal."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    def __call__(self, content_uuid: str, asset_path: str | None) -> str:
        self.calls.append((content_uuid, asset_path))
        return f"https://stub.invalid/{content_uuid}"


def _publish(db_conn, seeded, upload):
    """
    Drive the real `publish_item` for one Instagram channel.

    A real channel is required rather than an empty list: the upload is LAZY, so
    a zero-channel run never reaches it and every assertion below would pass
    against a control that does not exist. `FakeZernioPublisher` is the
    contract-grounded transport the rest of the publish suite uses, and
    `build_post_info` is the production payload builder -- nothing between
    `publish_item` and the provenance check is faked.
    """
    item_id, channel_id = seeded
    fake = FakeZernioPublisher(platform="instagram")
    target = ChannelTarget(
        channel_id=channel_id,
        platform="instagram",
        post_info=build_post_info("instagram", "a caption. Made with AI."),
    )
    results = publish_item(
        db_conn, item_id, [target], {channel_id: fake}, upload
    )
    return upload, results, fake


# ---------------------------------------------------------------------------
# 1. A tampered artifact never reaches the uploader
# ---------------------------------------------------------------------------


def test_bytes_rewritten_after_signing_are_refused_before_the_upload(
    db_conn, signed_asset
):
    """
    The measured failure mode, not a theoretical one. `c2pa_embed`'s own module
    comment records it: rewrite a signed file's pixels and the JUMBF box
    SURVIVES -- the manifest is still present and readable, and only the
    validation STATE goes to 'Invalid'. So a check for "is there a manifest"
    would pass on this file. The state is what is checked.

    The channel FAILS rather than the item aborting, and it fails through
    `_publish_one_channel`'s upload handler -- the one site that clears the
    intent marker, because an upload that never returned a URL is provably
    upstream of `adapter.publish`. So: no upload, no platform call, no marker
    left behind for a human to reconcile.
    """
    seeded = _seed(db_conn, signed_asset, with_lineage=True)

    # The substitution: same path, valid image, different bytes, manifest box
    # carried over. This is what an attacker with work-dir write access does,
    # and it is also what an accidental re-encode does.
    tampered = bytearray(signed_asset.read_bytes())
    tampered[-64:] = b"\x00" * 64
    signed_asset.write_bytes(bytes(tampered))

    upload, results, fake = _publish(db_conn, seeded, RecordingUpload())

    assert [r.status for r in results] == ["failed"]
    assert "validation state" in (results[0].error or "")
    assert upload.calls == [], (
        "the refusal must land BEFORE the upload -- bytes in a world-readable "
        "bucket cannot be recalled"
    )
    assert fake.publish_call_count(seeded[0], seeded[1]) == 0


def test_a_stripped_manifest_is_refused(db_conn, signed_asset):
    """
    The other half: the file is replaced wholesale with an unsigned image.

    `verify_manifest` raises `ManifestMissing` here rather than returning a bad
    state, so the two branches of `_require_provenance` are separately reached
    and separately pinned.
    """
    seeded = _seed(db_conn, signed_asset, with_lineage=True)
    Image.new("RGB", (1080, 1350), (90, 20, 20)).save(signed_asset, quality=92)

    upload, results, fake = _publish(db_conn, seeded, RecordingUpload())

    assert [r.status for r in results] == ["failed"]
    assert "no readable C2PA manifest" in (results[0].error or "")
    assert upload.calls == []
    assert fake.publish_call_count(seeded[0], seeded[1]) == 0


def test_an_untouched_signed_artifact_publishes(db_conn, signed_asset):
    """
    The other direction, and it matters as much: a control that refuses the
    legitimate case gets switched off, and a switched-off control reads as
    covered.
    """
    seeded = _seed(db_conn, signed_asset, with_lineage=True)
    upload, results, _fake = _publish(db_conn, seeded, RecordingUpload())
    assert [r.status for r in results] == ["published"]
    assert [path for _uuid, path in upload.calls] == [str(signed_asset)]


# ---------------------------------------------------------------------------
# 2. A hand-made post is not refused -- the reason this is not in upload_asset
# ---------------------------------------------------------------------------


def test_a_hand_made_post_with_no_manifest_is_NOT_refused(db_conn, tmp_path):
    """
    Why the check is HERE and not inside `publish.upload.upload_asset`, which is
    where the audit finding proposed it.

    `upload_asset` is also `ops/submit.run_submit`'s uploader, and `run_submit`
    publishes hand-written posts: an operator's own image, with no C2PA manifest
    and no reason to have one. `ops/submit.py` contains no c2pa code at all, by
    design -- REQ-002's C2PA clause is about AI-generated media. An unconditional
    `verify_manifest` in `upload_asset` would have refused every hand-made post
    in the system.

    The discriminator is D-50's lineage fact, `content_variants.generation_job_id`,
    written by `generate_variant` in the same UPDATE as `asset_path` and left
    NULL by `run_submit`. It is a database fact, not a property of the file, so
    an attacker with work-dir write access cannot flip it.
    """
    hand_made = tmp_path / "operator-photo.jpg"
    Image.new("RGB", (1080, 1350), (10, 40, 90)).save(hand_made, quality=92)
    assert _has_no_manifest(hand_made), "the premise: hand-made bytes are unsigned"

    seeded = _seed(db_conn, hand_made, with_lineage=False)
    upload, results, _fake = _publish(db_conn, seeded, RecordingUpload())
    assert [r.status for r in results] == ["published"]
    assert [path for _uuid, path in upload.calls] == [str(hand_made)]


def _has_no_manifest(path: pathlib.Path) -> bool:
    from generation.c2pa_embed import ManifestMissing

    try:
        c2pa_embed.verify_manifest(path)
    except ManifestMissing:
        return True
    return False


def test_a_hand_made_post_whose_bytes_are_swapped_is_still_not_refused_here(
    db_conn, tmp_path
):
    """
    The honest limit of this control, written down rather than implied.

    A hand-made item has no signature, so there is nothing to verify and this
    path cannot detect a substitution in its bytes. That is not a hole this fix
    left open -- it is the state of the world for unsigned media, and the answer
    is a signature, not a stronger check. Pinned so nobody later reads the
    presence of this file as covering `run_submit`.
    """
    hand_made = tmp_path / "operator-photo.jpg"
    Image.new("RGB", (1080, 1350), (10, 40, 90)).save(hand_made, quality=92)
    seeded = _seed(db_conn, hand_made, with_lineage=False)

    Image.new("RGB", (1080, 1350), (200, 0, 0)).save(hand_made, quality=92)
    upload, results, _fake = _publish(db_conn, seeded, RecordingUpload())
    assert [r.status for r in results] == ["published"]
    assert upload.calls, "unsigned media has no provenance to lose"


# ---------------------------------------------------------------------------
# 3. Absence is somebody else's refusal, and a better-worded one
# ---------------------------------------------------------------------------


def test_a_missing_artifact_is_left_to_the_uploaders_own_refusal(db_conn, tmp_path):
    """
    A work-dir sweep (WR-10, unfixed) deletes the artifact. The right message is
    `upload_asset`'s `no such asset file`, not a provenance complaint that sends
    the operator hunting for tampering.

    So `_require_provenance` returns for a path that is not a file, and the
    guarantee that something still refuses is that `upload_asset` runs on the
    very next line. Asserted here through the REAL function rather than a
    double, because a double is exactly what let CR-01 through for a phase.
    """
    from publish.upload import upload_asset

    gone = tmp_path / "swept" / "final-job-0.jpg"
    seeded = _seed(db_conn, gone, with_lineage=True)

    _upload, results, fake = _publish(db_conn, seeded, upload_asset)
    assert [r.status for r in results] == ["failed"]
    assert "no such asset file" in (results[0].error or "")
    assert "provenance" not in (results[0].error or "").lower(), (
        "absence must not be reported as tampering -- it sends the operator "
        "hunting for the wrong fault"
    )
    assert fake.publish_call_count(seeded[0], seeded[1]) == 0


# ---------------------------------------------------------------------------
# 4. Non-vacuity: the check is reached, and it is what refuses
# ---------------------------------------------------------------------------


def test_the_provenance_check_is_actually_reached_on_the_publish_path(
    db_conn, signed_asset, monkeypatch
):
    """
    Every test above would also pass if `_require_provenance` were dead code and
    something else happened to refuse. This observes the call at the seam, on the
    LEGITIMATE path, where nothing else has any reason to raise.

    Ordering is asserted too: verified, then uploaded, in that order. A check
    that ran after the upload would satisfy "it was called" and protect nothing.
    """
    order: list[str] = []
    real = orchestrator._require_provenance

    def spy(asset_path, content_item_id):
        order.append("verify")
        return real(asset_path, content_item_id)

    monkeypatch.setattr(orchestrator, "_require_provenance", spy)

    seeded = _seed(db_conn, signed_asset, with_lineage=True)

    class OrderingUpload(RecordingUpload):
        def __call__(self, content_uuid, asset_path):
            order.append("upload")
            return super().__call__(content_uuid, asset_path)

    _upload, results, _fake = _publish(db_conn, seeded, OrderingUpload())
    assert [r.status for r in results] == ["published"]
    assert order == ["verify", "upload"]


def test_the_lineage_flag_comes_off_the_row_and_not_from_the_file(
    db_conn, signed_asset
):
    """
    `_content_ref`'s third value is what decides whether provenance is demanded,
    so it is worth one direct assertion: it is `generation_job_id IS NOT NULL`
    on the SELECTED variant, read from the database.

    Inferring it from the file instead -- "does this carry a manifest?" -- would
    be the bypass in its purest form: strip the manifest and the check that
    would have caught you stops applying.
    """
    generated, _ = _seed(db_conn, signed_asset, with_lineage=True)
    hand_made, _ = _seed(db_conn, signed_asset, with_lineage=False)

    assert orchestrator._content_ref(db_conn, generated)[2] is True
    assert orchestrator._content_ref(db_conn, hand_made)[2] is False
