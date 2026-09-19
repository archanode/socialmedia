r"""
`submit_variant`: the variant-aware entry point, and the four structural refusals.

What this is for
-----------------
`run_submit` INSERTS the `content_items` and `content_variants` rows it
publishes -- correct for a hand-written post, and exactly wrong for a generated
one, where the rows, the bytes, the caption and the five gate verdicts already
exist. Publishing through `run_submit` would create a SECOND variant carrying
media the gates never judged.

So the guarantee this file pins is not "a post goes out". It is T-03-21: media
that the pipeline did not generate, or that the gates did not clear, is
STRUCTURALLY unpublishable through this path -- and the refusals happen before
`approve_and_begin`, so the operator is never paged to authorise a post that
cannot happen.

Everything downstream is deliberately untouched. Phase 3 FEEDS the publish path
(D-36); it does not modify it. `post_info_for` remains the only construction
site, `publish/guard.py` remains the enforcement point, and the assertions here
are made against what the ADAPTER received -- a builder-only assertion cannot
tell a wired path from an unwired one.
"""

from __future__ import annotations

import json
import pathlib

import pytest
from PIL import Image

import ops.submit as submit_module
from connectors.fakes.fake_zernio import FakeZernioPublisher
from generation.qa_gates import COMPLIANCE_KEY, GATE_ORDER
from ops.record_probe import record_probe
from ops.submit import (
    NoSelectedVariant,
    VariantGateFailed,
    VariantNotGated,
    VariantNotGenerated,
    VariantNotPublishable,
    submit_variant,
)
from publish.guard import DISCLOSURE_FIELDS
from tests.conftest import seed_content_attributes

from tests.test_publish_idempotency import (  # reuse 02-01's proven doubles
    ApprovalNotifier,
    RecordingUpload,
    _seed_asset,
    _seed_channel,
    adapter_factory,
)

CAPTION = "A calm Sunday hand of gin rummy. Made with AI."

#: The `content_variants.asset_path` a generated variant carries: a LOCAL FILE
#: on this machine, set by `_signed_asset_file` below.
#:
#: It used to be a URL constant, and that single line is what let CR-01 through
#: undetected for a whole phase. `publish.upload.upload_asset` -- the production
#: seam `submit_variant` calls -- does `pathlib.Path(...).is_file()` and refuses
#: anything else, so a URL seeded here can only ever pass against a recording
#: double that replaced `upload_asset` itself. Every test in this file agreed
#: with the double instead of with the function.
ASSET_PATH: str = ""

#: "the caller did not say", distinct from an explicit `asset_path=None`.
_DEFAULT_ASSET = object()


@pytest.fixture(scope="module", autouse=True)
def _signed_asset_file(tmp_path_factory):
    """
    Real bytes on disk, standing in for what `generate_variant` leaves behind.

    Module-scoped and autouse because `seed_generated_item`'s default has to
    resolve to it, and a signed artifact is immutable once written -- there is
    nothing for one test to do to it that another would notice.

    ACTUALLY SIGNED as of T-03-26, which it was not before: this fixture was
    named `_signed_asset_file`, its docstring said "what `generate_variant`
    leaves behind", and it wrote a bare JPEG. That was harmless while nothing
    downstream looked, and it stopped being harmless the moment
    `publish_item` began re-verifying provenance immediately before the upload.
    A fixture whose name asserts a property it does not have is a test that
    passes for a reason nobody chose.

    A throwaway signer under tmp, never the production
    `C:\\ProgramData\\media-system\\c2pa` directory -- `test_c2pa_embed.py`'s
    fixture makes the isolation argument and it applies unchanged.
    """
    global ASSET_PATH
    from generation import c2pa_embed

    work = tmp_path_factory.mktemp("generated")
    raw = work / "composite.jpg"
    Image.new("RGB", (1080, 1350), (28, 64, 44)).save(raw, quality=92)
    path = c2pa_embed.embed_manifest(
        raw,
        work / "final-job-0.jpg",
        model="text2image_soul_v2",
        prompt_digest=c2pa_embed.digest_prompt("a card table still life"),
        signing_dir=tmp_path_factory.mktemp("c2pa-signer"),
    )
    ASSET_PATH = str(path)
    yield path
    ASSET_PATH = ""


def passing_verdicts(**overrides) -> dict:
    """All five REQ-018 gates passing, plus a passing caption verdict."""
    verdicts = {
        gate: {"passed": True, "skipped": False, "detail": {}} for gate in GATE_ORDER
    }
    verdicts[COMPLIANCE_KEY] = {"passed": True, "verdict": "allow"}
    verdicts.update(overrides)
    return verdicts


def seed_generated_item(
    conn,
    asset_id,
    *,
    qa_json=None,
    caption=CAPTION,
    asset_path=_DEFAULT_ASSET,
    is_selected=True,
    with_lineage=True,
    kind="image",
):
    """
    A content item as the GENERATION STAGE leaves it: an item, a selected
    variant with bytes, a caption and verdicts, and a generation_jobs row
    proving the media came out of this pipeline.
    """
    # A sentinel rather than `None`, because `asset_path=None` is a REAL case
    # here: `test_refused_when_the_variant_has_no_bytes_or_no_caption` seeds a
    # NULL column on purpose, and a default that swallowed it would delete that
    # refusal's coverage while leaving the test green.
    asset_path = ASSET_PATH if asset_path is _DEFAULT_ASSET else asset_path
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, %s, 'generated') RETURNING id",
        (asset_id, kind),
    ).fetchone()[0]
    # REQ-021 (plan 05-03). A pipeline-made item's attributes come from the
    # calendar, which writes them in the item's own transaction; a hand-seeded
    # item has to say so explicitly or the publish guard refuses it before any
    # of the four variant refusals this file is about can run.
    seed_content_attributes(conn, item_id)
    variant_id = conn.execute(
        "INSERT INTO content_variants "
        "(content_item_id, label, asset_path, caption_text, qa_json, is_selected) "
        "VALUES (%s, 'v1', %s, %s, %s, %s) RETURNING id",
        (
            item_id,
            asset_path,
            caption,
            json.dumps(passing_verdicts() if qa_json is None else qa_json),
            is_selected,
        ),
    ).fetchone()[0]
    if with_lineage:
        job_id = conn.execute(
            "INSERT INTO generation_jobs "
            "(variant_id, provider, model, status) "
            "VALUES (%s, 'higgsfield', 'text2image_soul_v2', 'completed') "
            "RETURNING id",
            (variant_id,),
        ).fetchone()[0]
        conn.execute(
            "UPDATE content_variants SET generation_job_id = %s WHERE id = %s",
            (job_id, variant_id),
        )
    return item_id, variant_id


@pytest.fixture()
def generated(clean_b5_tables, clean_capability_probes):
    """
    One asset with an Instagram and a Facebook channel, and one generated item.

    `clean_capability_probes` is required even by tests that never mention a
    probe: a real probe row the operator recorded would otherwise lift a gate a
    refusal test is asserting, and the test would pass for a reason unrelated to
    the code.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    channels = {
        "instagram": _seed_channel(
            conn, asset_id, "@gen_ig", platform="instagram", account="zernio-ig"
        ),
        "facebook": _seed_channel(
            conn, asset_id, "@gen_fb", platform="facebook", account="zernio-fb"
        ),
    }
    item_id, variant_id = seed_generated_item(conn, asset_id)
    return conn, asset_id, channels, item_id, variant_id


def drive(conn, item_id, *, handles, adapters, upload=None, notifier=None):
    return submit_variant(
        conn,
        content_item_id=item_id,
        channel_handles=list(handles),
        notifier=notifier or ApprovalNotifier(),
        adapter_for=adapter_factory(adapters),
        upload=upload if upload is not None else RecordingUpload(),
    )


def adapter_post_info(fake, content_item_id, channel_id):
    for call in fake.calls:
        if (
            call["method"] == "publish"
            and call["content_item_id"] == content_item_id
            and call["channel_id"] == channel_id
        ):
            return call["post_info"]
    return None


# ---------------------------------------------------------------------------
# 1. The happy path: the VARIANT's words and the VARIANT's media
# ---------------------------------------------------------------------------


class StorageStub:
    """
    `supabase.storage.from_(BUCKET)`, and nothing above it.

    The point of stubbing HERE rather than at `upload_asset` is that everything
    above this line stays production code: the `is_file()` precondition, the
    object key derivation, the content-type derivation and the byte read all
    run for real.
    """

    def __init__(self) -> None:
        self.uploads: list[tuple[str, bytes, dict]] = []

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


def test_it_publishes_through_the_real_upload_asset_not_a_double(generated):
    r"""
    The generation -> publish seam, with `upload_asset` itself in the path.

    CR-01. Every other test in this file injects `RecordingUpload`, which
    accepts whatever it is handed and returns a URL. That double is what made a
    whole phase's worth of green tests compatible with a column holding a URL
    where `upload_asset` requires a file:

        UploadRefused: no such asset file: https:/xxxx.supabase.co/...

    Here the only thing faked is the Supabase CLIENT. `upload_asset` runs, so
    its precondition runs, so seeding this file's variant with a URL again --
    or having `generate_variant` write one -- turns this green test red.
    """
    import functools

    from publish.upload import upload_asset

    conn, _asset_id, channels, item_id, _variant_id = generated
    channel_id = channels["instagram"]
    fake = FakeZernioPublisher(platform="instagram")
    client = StorageStub()

    result = drive(
        conn,
        item_id,
        handles=("@gen_ig",),
        adapters={channel_id: fake},
        upload=functools.partial(upload_asset, client=client),
    )

    assert [r.status for r in result.results] == ["published"], (
        f"the publish failed with the real upload seam in the path: "
        f"{[r.error for r in result.results]}"
    )

    # Exactly one object, keyed by the item's uuid (D-35), carrying the
    # variant's own bytes.
    assert len(client.uploads) == 1
    key, body, options = client.uploads[0]
    assert key == result.content_uuid
    assert body == pathlib.Path(ASSET_PATH).read_bytes()
    assert options["content-type"] == "image/jpeg"

    # And the URL the platform was handed is the one storage returned for that
    # key -- not a value this test or the variant row invented.
    shipped_url = next(
        c["asset_path"] for c in fake.calls if c["method"] == "publish"
    )
    assert shipped_url == client.get_public_url(key)


def test_a_variant_whose_asset_path_is_not_a_local_file_fails_at_upload(generated):
    """
    The negative control for the test above, and the exact CR-01 symptom.

    Without this, the positive test could pass because `upload_asset` had been
    quietly loosened to accept anything. This pins the refusal that makes the
    positive test meaningful: a URL in `asset_path` is not publishable, and the
    channel fails at the upload rather than posting something.
    """
    import functools

    from publish.upload import upload_asset

    conn, asset_id, channels, _item_id, _variant_id = generated
    channel_id = channels["instagram"]
    item_id, _variant = seed_generated_item(
        conn,
        asset_id,
        asset_path=(
            "https://fake.supabase.invalid/storage/v1/object/public/"
            "content-assets/x.jpg"
        ),
    )
    fake = FakeZernioPublisher(platform="instagram")
    client = StorageStub()

    result = drive(
        conn,
        item_id,
        handles=("@gen_ig",),
        adapters={channel_id: fake},
        upload=functools.partial(upload_asset, client=client),
    )

    assert [r.status for r in result.results] == ["failed"]
    assert "no such asset file" in (result.results[0].error or "")
    assert client.uploads == []
    assert [c for c in fake.calls if c["method"] == "publish"] == []


def test_a_gated_variant_publishes_with_its_own_caption_and_media(generated):
    """
    The caption on the wire is the variant's `caption_text`, byte-identical.

    Not "a caption", and not one this function composed. The string that reaches
    the platform must be the exact string the compliance filter judged and the
    gates recorded a verdict on -- any transformation between here and there
    means something unjudged was published.
    """
    conn, _asset_id, channels, item_id, variant_id = generated
    channel_id = channels["instagram"]
    fake = FakeZernioPublisher(platform="instagram")
    upload = RecordingUpload()

    result = drive(
        conn, item_id, handles=("@gen_ig",), adapters={channel_id: fake}, upload=upload
    )

    assert [r.status for r in result.results] == ["published"]
    shipped = adapter_post_info(fake, item_id, channel_id)
    assert shipped["caption"] == CAPTION
    assert shipped[DISCLOSURE_FIELDS["instagram"]] is True

    # The bytes uploaded are the VARIANT's asset_path, resolved by the publish
    # path itself -- this function does not pass media in, and must not.
    assert upload.calls == [(result.content_uuid, ASSET_PATH)]

    rows = conn.execute(
        "SELECT status, platform_post_id, ai_disclosed FROM publications "
        "WHERE content_item_id = %s",
        (item_id,),
    ).fetchall()
    assert len(rows) == 1
    assert rows[0][0] == "published"
    assert rows[0][1]
    assert rows[0][2] is True


def test_it_creates_no_second_variant_and_no_second_item(generated):
    """
    The one-line difference from `run_submit`, and the reason this exists.

    `run_submit` inserts the rows it publishes. Doing that here would attach a
    fresh variant -- with no qa_json and no lineage -- to an item whose gates
    already ran, and the post would go out carrying media nothing judged.
    """
    conn, asset_id, channels, item_id, variant_id = generated
    channel_id = channels["instagram"]

    drive(
        conn,
        item_id,
        handles=("@gen_ig",),
        adapters={channel_id: FakeZernioPublisher(platform="instagram")},
    )

    assert (
        conn.execute(
            "SELECT count(*) FROM content_items WHERE asset_id = %s", (asset_id,)
        ).fetchone()[0]
        == 1
    )
    variants = conn.execute(
        "SELECT id FROM content_variants WHERE content_item_id = %s", (item_id,)
    ).fetchall()
    assert [v[0] for v in variants] == [variant_id]


# ---------------------------------------------------------------------------
# 2. The four structural refusals (T-03-21) -- all BEFORE the operator is paged
# ---------------------------------------------------------------------------


def _refusal_case(conn, asset_id, **kwargs):
    item_id, _variant_id = seed_generated_item(conn, asset_id, **kwargs)
    return item_id


def test_refused_when_no_variant_is_selected(generated):
    """
    `is_selected` is computed from `all_passed` and from nothing else, so
    "nothing is selected" means the gates either did not run or refused.
    """
    conn, asset_id, channels, _item, _variant = generated
    item_id = _refusal_case(conn, asset_id, is_selected=False)
    with pytest.raises(NoSelectedVariant):
        drive(conn, item_id, handles=("@gen_ig",), adapters={})


@pytest.mark.parametrize("missing_field", ["asset_path", "caption"])
def test_refused_when_the_variant_has_no_bytes_or_no_caption(generated, missing_field):
    """
    An empty caption is not cosmetic: D-49 puts the AI disclosure IN the caption,
    and that is the disclosure control this project actually trusts -- the
    self-signed C2PA manifest is explicitly not one.
    """
    conn, asset_id, _channels, _item, _variant = generated
    item_id = _refusal_case(conn, asset_id, **{missing_field: None})
    with pytest.raises(NoSelectedVariant):
        drive(conn, item_id, handles=("@gen_ig",), adapters={})


@pytest.mark.parametrize("absent_gate", list(GATE_ORDER))
def test_refused_when_any_one_of_the_five_gates_is_missing(generated, absent_gate):
    """
    Parametrised over `GATE_ORDER` itself rather than over a typed-out list, so
    a sixth gate is covered here the moment it is added.

    A missing verdict is refused for the reason `all_passed` gives: "we did not
    get around to checking" is not a pass, and a missing key and a failed gate
    are indistinguishable to anyone querying the column later.
    """
    conn, asset_id, _channels, _item, _variant = generated
    verdicts = passing_verdicts()
    del verdicts[absent_gate]
    item_id = _refusal_case(conn, asset_id, qa_json=verdicts)
    with pytest.raises(VariantNotGated, match=absent_gate):
        drive(conn, item_id, handles=("@gen_ig",), adapters={})


def test_refused_when_the_safety_gate_failed(generated):
    conn, asset_id, _channels, _item, _variant = generated
    item_id = _refusal_case(
        conn,
        asset_id,
        qa_json=passing_verdicts(safety={"passed": False, "detail": {"nsfw": True}}),
    )
    with pytest.raises(VariantGateFailed, match="safety"):
        drive(conn, item_id, handles=("@gen_ig",), adapters={})


def test_refused_when_a_gate_was_SKIPPED_rather_than_failed(generated):
    """
    Skipped is not passed. The gate engine short-circuits after a cheap failure,
    so a skipped expensive gate is the normal companion of a failure -- and if
    skipped read as pass here, the one artifact whose cheap gate refused would
    be the one that sailed through.

    THE EXAMPLE MOVED FROM `aesthetic` TO `safety` ON 2026-09-18, and the reason
    is the point rather than a detail: `aesthetic` became ADVISORY, so a skipped
    one is no longer a refusal and this test would have been asserting the
    opposite of the rule. The property it defends -- skipped is not passed --
    is unchanged for every gate that still blocks.
    """
    conn, asset_id, _channels, _item, _variant = generated
    item_id = _refusal_case(
        conn,
        asset_id,
        qa_json=passing_verdicts(safety={"passed": True, "skipped": True}),
    )
    with pytest.raises(VariantGateFailed, match="safety"):
        drive(conn, item_id, handles=("@gen_ig",), adapters={})


def test_a_skipped_ADVISORY_gate_does_not_refuse_the_publish(generated):
    """
    The other side of the boundary, so it is documented rather than implied.
    An advisory gate may fail and may be skipped; neither stops a post. What it
    may NOT be is absent -- `missing` still reads GATE_ORDER, because a verdict
    that was never recorded is a gate that never ran, and the advisory findings
    are what feed the art direction.
    """
    conn, asset_id, _channels, _item, _variant = generated
    item_id = _refusal_case(
        conn,
        asset_id,
        qa_json=passing_verdicts(aesthetic={"passed": False, "skipped": True}),
    )
    # No VariantGateFailed: it gets past the gate check entirely.
    try:
        drive(conn, item_id, handles=("@gen_ig",), adapters={})
    except VariantGateFailed as exc:  # pragma: no cover - the regression
        raise AssertionError(f"an advisory gate refused the publish: {exc}")
    except Exception:
        pass  # anything further downstream is not what this test is about


def test_refused_when_the_caption_failed_compliance(generated):
    """The words are as publishable-or-not as the picture."""
    conn, asset_id, _channels, _item, _variant = generated
    verdicts = passing_verdicts()
    verdicts[COMPLIANCE_KEY] = {"passed": False, "verdict": "deny"}
    item_id = _refusal_case(conn, asset_id, qa_json=verdicts)
    with pytest.raises(VariantGateFailed):
        drive(conn, item_id, handles=("@gen_ig",), adapters={})


def test_refused_when_the_media_has_no_generation_lineage(generated):
    """
    D-50. Library and reference assets -- a Miro board image, stock, anything a
    human dropped into the bucket -- are a STYLE BASIS and are never
    republished. The only evidence that bytes came out of this pipeline is a
    `generation_jobs` row pointing at this exact variant, so that is what is
    required.
    """
    conn, asset_id, _channels, _item, _variant = generated
    item_id = _refusal_case(conn, asset_id, with_lineage=False)
    with pytest.raises(VariantNotGenerated):
        drive(conn, item_id, handles=("@gen_ig",), adapters={})


def test_a_lineage_row_belonging_to_ANOTHER_variant_does_not_count(generated):
    """
    The lax version of the D-50 check -- "generation_job_id is not null" -- is
    satisfied by a FK pointed anywhere. Requiring the job to belong to THIS
    variant is what makes the column evidence rather than decoration.
    """
    conn, asset_id, _channels, _item, other_variant = generated
    borrowed = conn.execute(
        "SELECT id FROM generation_jobs WHERE variant_id = %s", (other_variant,)
    ).fetchone()[0]
    item_id, variant_id = seed_generated_item(conn, asset_id, with_lineage=False)
    conn.execute(
        "UPDATE content_variants SET generation_job_id = %s WHERE id = %s",
        (borrowed, variant_id),
    )
    with pytest.raises(VariantNotGenerated):
        drive(conn, item_id, handles=("@gen_ig",), adapters={})


def test_a_hand_written_run_submit_variant_is_refused_here(generated):
    """
    Not a gap -- the point. `run_submit` records a hand-made post AS hand-made
    (no lineage, no verdicts), and that post's path is `run_submit`. This
    entry point publishes machine-made media only, and the two do not overlap.
    """
    conn, asset_id, _channels, _item, _variant = generated
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'draft') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO content_variants "
        "(content_item_id, label, asset_path, caption_text, is_selected) "
        "VALUES (%s, 'hand-written', %s, %s, true)",
        (item_id, r"C:\clips\hero.jpg", "a hand-written post"),
    )
    with pytest.raises(VariantNotPublishable):
        drive(conn, item_id, handles=("@gen_ig",), adapters={})


@pytest.mark.parametrize(
    "refusal", [NoSelectedVariant, VariantNotGated, VariantGateFailed, VariantNotGenerated]
)
def test_every_refusal_shares_one_catchable_base(refusal):
    """
    So `except VariantNotPublishable: refuse` is correct for every reason -- and
    for reasons added later. Siblings would let a new refusal escape the handler
    the CLI and the orchestrator already wrote.
    """
    assert issubclass(refusal, VariantNotPublishable)
    assert refusal.reason != VariantNotPublishable.reason


# ---------------------------------------------------------------------------
# 3. A refusal leaves NO trace on the outside world
# ---------------------------------------------------------------------------


def test_a_refused_variant_produces_no_approval_no_intent_and_no_upload(generated):
    """
    The refusals sit before `approve_and_begin` for a reason an operator feels:
    being woken to authorise a post that structurally cannot happen. And an
    upload that ran before the refusal would already have put an ungated asset
    in a world-readable bucket.
    """
    conn, asset_id, channels, _item, _variant = generated
    item_id = _refusal_case(conn, asset_id, with_lineage=False)
    notifier = ApprovalNotifier()
    upload = RecordingUpload()

    with pytest.raises(VariantNotGenerated):
        submit_variant(
            conn,
            content_item_id=item_id,
            channel_handles=["@gen_ig"],
            notifier=notifier,
            adapter_for=adapter_factory({channels["instagram"]: object()}),
            upload=upload,
        )

    assert notifier.requests == []
    assert upload.calls == []
    for table in ("approvals", "publications"):
        assert (
            conn.execute(
                f"SELECT count(*) FROM {table} WHERE content_item_id = %s", (item_id,)
            ).fetchone()[0]
            == 0
        )
    assert (
        conn.execute("SELECT count(*) FROM write_ahead_intents").fetchone()[0] == 0
    )


# ---------------------------------------------------------------------------
# 4. CR-02: exactly one media-items spelling reaches the builder
# ---------------------------------------------------------------------------


def test_the_facebook_payload_carries_exactly_one_media_items_spelling(
    generated, monkeypatch
):
    """
    The CR-02 pin, asserted on the REAL path.

    `build_facebook_post_info` takes `media_items` as a named parameter AND
    accepts `**overrides`, where the wire spelling `mediaItems` would ride
    through as an opaque passenger. Passing both is not a duplicate -- the
    override wins after validation, so the two spellings can carry DIFFERENT
    media and the post ships whichever one happened to be applied last. The
    outbound payload must therefore contain the wire spelling once and the
    python spelling never.
    """
    conn, _asset_id, channels, item_id, _variant = generated
    record_probe(
        conn,
        platform="facebook",
        capability="ai_disclosure",
        media_type="photo",
        evidence="test fixture: provenance_info observed forwarded",
    )
    channel_id = channels["facebook"]
    fake = FakeZernioPublisher(platform="facebook")

    seen: list[dict] = []
    real = submit_module.build_facebook_post_info

    def spy(**kwargs):
        # The BUILDER's own arguments, before it merges anything: this is where
        # both spellings would be visible if both were passed.
        seen.append(dict(kwargs))
        return real(**kwargs)

    monkeypatch.setattr(submit_module, "build_facebook_post_info", spy)

    result = drive(conn, item_id, handles=("@gen_fb",), adapters={channel_id: fake})

    assert len(seen) == 1
    assert "media_items" in seen[0]
    assert "mediaItems" not in seen[0], (
        "both media-items spellings reached the builder; the override would "
        "silently win over the validated parameter"
    )

    shipped = adapter_post_info(fake, item_id, channel_id)
    assert shipped is not None
    assert "media_items" not in shipped
    assert isinstance(shipped["mediaItems"], list) and shipped["mediaItems"]
    assert [r.status for r in result.results] == ["published"]


# ---------------------------------------------------------------------------
# 5. The CLI verb
# ---------------------------------------------------------------------------


def test_the_cli_exposes_submit_variant_without_breaking_submit():
    """
    Phase 2's operator instructions, tests and HANDOFF all type
    `ops/submit.py --asset ... --file ...`. Adding a verb must not invalidate
    any of them, so bare flags still mean `submit`.
    """
    import argparse

    with pytest.raises(SystemExit):
        submit_module.main(["submit-variant", "--channels", "@gen_ig"])

    # And `submit` still refuses to run half-specified rather than defaulting.
    with pytest.raises(SystemExit):
        submit_module.main(["--asset", "x"])


def test_every_key_submit_variant_reads_is_one_publishable_variant_returns():
    """
    STUB DRIFT, caught structurally.

    `submit_variant` reads its item as `item["..."]`, and tests monkeypatch
    `_publishable_variant` with hand-built dicts. When `format` was added to the
    real return on 2026-09-11, one stub was not updated and the failure surfaced
    as `KeyError: 'format'` from inside production code -- a real function
    blamed for a fake one's omission.

    So the REAL function's return keys are compared against what the code
    actually subscripts, by AST rather than by reading the docstring. A key
    added to one and not the other fails here, at the seam, instead of in
    whichever unrelated test happens to use the oldest stub.
    """
    import ast
    import inspect
    import textwrap

    from ops import submit as submit_module

    tree = ast.parse(textwrap.dedent(inspect.getsource(submit_module.submit_variant)))
    read: set[str] = set()
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Subscript)
            and isinstance(node.value, ast.Name)
            and node.value.id == "item"
            and isinstance(node.slice, ast.Constant)
            and isinstance(node.slice.value, str)
        ):
            read.add(node.slice.value)

    assert read, "the scan found no item[...] reads -- it has stopped working"

    returned = set()
    fn_tree = ast.parse(
        textwrap.dedent(inspect.getsource(submit_module._publishable_variant))
    )
    for node in ast.walk(fn_tree):
        if isinstance(node, ast.Dict):
            for key in node.keys:
                if isinstance(key, ast.Constant) and isinstance(key.value, str):
                    returned.add(key.value)

    missing = read - returned
    assert not missing, (
        f"submit_variant reads {sorted(missing)} from its item, and "
        f"_publishable_variant does not return it. Either the read is wrong or "
        f"the return is incomplete -- and every hand-built stub in the suite is "
        f"now wrong too."
    )


# ---------------------------------------------------------------------------
# 3. The unattended auto-publish branch (2026-09-12)
# ---------------------------------------------------------------------------
#
# When EVERY target channel is `unattended`, the operator authorised posting
# without being asked. submit_variant then skips the Telegram round trip and
# publishes on the autonomy decision, notifying AFTER the post. The outbox,
# disclosure and crash-window idempotency are the SAME shared path the gated
# post takes -- only the decider differs -- so these tests pin the two things
# that are genuinely new: the branch condition, and the one notification that
# is now the operator's only signal a post went out.


class RecordingPager:
    """
    A notifier that records `page` calls and FAILS if the approval flow is
    reached. On the unattended path `request_approval` is invoked with
    `notifier=None` inside the orchestrator, so the notifier handed to
    `submit_variant` must never have its `request_approval` touched -- raising
    here turns "it quietly asked anyway" into a red test instead of a silent
    Telegram prompt nobody wanted.
    """

    def __init__(self):
        self.pages: list[dict] = []

    def page(self, title, body, **meta):
        self.pages.append({"title": title, "body": body, "meta": meta})

    def request_approval(self, *a, **k):
        raise AssertionError(
            "the unattended path must not ask the operator for approval"
        )


def _set_unattended(conn, *channel_ids):
    for cid in channel_ids:
        conn.execute(
            "UPDATE channels SET autonomy_level = 'unattended' WHERE id = %s", (cid,)
        )


def test_an_unattended_channel_auto_publishes_without_asking(generated):
    """
    The post goes out, the operator is NOT asked, and the decision is recorded
    as `auto` -- the audit answer to "who approved this" is "the autonomy level
    the operator set", not a human tap that never happened.
    """
    conn, _asset_id, channels, item_id, _variant_id = generated
    channel_id = channels["instagram"]
    _set_unattended(conn, channel_id)
    fake = FakeZernioPublisher(platform="instagram")
    pager = RecordingPager()

    result = drive(
        conn, item_id, handles=("@gen_ig",), adapters={channel_id: fake}, notifier=pager
    )

    # Published through the SAME path the gated post uses.
    assert [r.status for r in result.results] == ["published"]
    assert adapter_post_info(fake, item_id, channel_id)["caption"] == CAPTION
    # REQ-002 disclosure is preserved on the auto path (shared construction site).
    assert (
        adapter_post_info(fake, item_id, channel_id)[DISCLOSURE_FIELDS["instagram"]]
        is True
    )

    # The decision row says a machine decided it, in one transaction with the post.
    decided_via, decision = conn.execute(
        "SELECT decided_via, decision FROM approvals WHERE content_item_id = %s",
        (item_id,),
    ).fetchone()
    assert (decided_via, decision) == ("auto", "approved")

    pubs = conn.execute(
        "SELECT status, ai_disclosed FROM publications WHERE content_item_id = %s",
        (item_id,),
    ).fetchall()
    assert pubs == [("published", True)]


def test_the_auto_publish_notification_is_the_operators_only_signal(generated):
    """
    A `page` fires after the post, naming the channel that reached the platform,
    and a `publish.auto_published` event is the durable record behind it.
    """
    conn, _asset_id, channels, item_id, _variant_id = generated
    channel_id = channels["instagram"]
    _set_unattended(conn, channel_id)
    pager = RecordingPager()

    drive(
        conn,
        item_id,
        handles=("@gen_ig",),
        adapters={channel_id: FakeZernioPublisher(platform="instagram")},
        notifier=pager,
    )

    assert len(pager.pages) == 1
    assert "Auto-published" in pager.pages[0]["title"]
    assert "instagram" in pager.pages[0]["body"]

    ev = conn.execute(
        "SELECT detail FROM events WHERE category = 'publish.auto_published'"
    ).fetchone()
    assert ev is not None
    assert ev[0]["posted"] and ev[0]["posted"][0]["platform"] == "instagram"


def test_a_failed_telegram_notification_does_not_undo_the_post(generated):
    """
    The post is a one-way door. If the notification send throws, the post still
    happened and the publications row stands -- the notifier is best-effort,
    downstream of the commit.
    """
    conn, _asset_id, channels, item_id, _variant_id = generated
    channel_id = channels["instagram"]
    _set_unattended(conn, channel_id)

    class ExplodingPager(RecordingPager):
        def page(self, title, body, **meta):
            raise RuntimeError("telegram is down")

    result = drive(
        conn,
        item_id,
        handles=("@gen_ig",),
        adapters={channel_id: FakeZernioPublisher(platform="instagram")},
        notifier=ExplodingPager(),
    )

    assert [r.status for r in result.results] == ["published"]
    assert conn.execute(
        "SELECT count(*) FROM publications WHERE content_item_id = %s AND status='published'",
        (item_id,),
    ).fetchone()[0] == 1
    # The durable record is still written even when the page throws.
    assert conn.execute(
        "SELECT count(*) FROM events WHERE category = 'publish.auto_published'"
    ).fetchone()[0] == 1


def test_a_mixed_autonomy_item_still_asks_the_operator(generated):
    """
    `all`, not `any`: one gated channel in the target set means a human still
    owns the decision for the whole item. The operator IS asked, and the
    decision records `telegram`, not `auto`.
    """
    conn, _asset_id, channels, item_id, _variant_id = generated
    ig, fb = channels["instagram"], channels["facebook"]
    _set_unattended(conn, ig)  # fb stays gated

    notifier = ApprovalNotifier(decision="approve")
    result = drive(
        conn,
        item_id,
        handles=("@gen_ig", "@gen_fb"),
        adapters={
            ig: FakeZernioPublisher(platform="instagram"),
            fb: FakeZernioPublisher(platform="facebook"),
        },
        notifier=notifier,
    )

    # It asked (the gated channel forced a human decision for the whole item).
    assert len(notifier.requests) == 1
    assert {r.status for r in result.results} == {"published"}
    decided_via = conn.execute(
        "SELECT decided_via FROM approvals WHERE content_item_id = %s", (item_id,)
    ).fetchone()[0]
    assert decided_via == "telegram"
import pathlib


# ---------------------------------------------------------------------------
# The publish path and the selector must agree on "passed" (2026-09-18)
# ---------------------------------------------------------------------------


def test_the_publish_gate_check_reads_the_same_set_as_all_passed():
    """
    THE BUG, and it cost a post. `ops/submit.py` enumerated every gate in
    GATE_ORDER and raised on any that had not passed. `all_passed` had already
    been switched to BLOCKING_GATES when `aesthetic` became advisory -- so
    generation SELECTED word-match item 76's variant and the publisher then
    refused it three times until `publish.gave_up` marked the item terminal.
    A paid render, chosen by the pipeline and thrown away by the publisher,
    because the two halves disagreed about what "passed" means.

    Grep, because what is being defended is which CONSTANT the enumeration
    iterates -- and a behavioural test would pass just as happily against a
    hand-copied tuple that drifts next month.
    """
    src = pathlib.Path("ops/submit.py").read_text(encoding="utf-8")
    code = chr(10).join(
        line for line in src.splitlines() if not line.lstrip().startswith("#")
    )
    assert "for gate in BLOCKING_GATES" in code
    assert "for gate in GATE_ORDER" in code, (
        "the MISSING check must still read GATE_ORDER: an advisory gate may "
        "fail, but it may not be absent"
    )


def test_an_advisory_failure_does_not_refuse_the_publish():
    """Item 76's verdict shape, exactly as it was recorded."""
    from generation.qa_gates import BLOCKING_GATES, all_passed

    verdicts = {
        "spec": {"passed": True},
        "phash": {"passed": True},
        "vision_qa": {"passed": True},
        "aesthetic": {"passed": False, "aesthetic_score": 5},
        "safety": {"passed": True},
        "compliance": {"passed": True},
    }
    refused = [
        g
        for g in BLOCKING_GATES
        if verdicts[g].get("passed") is not True or verdicts[g].get("skipped")
    ]
    assert refused == []
    assert all_passed(verdicts) is True


def test_a_blocking_failure_still_refuses_the_publish():
    from generation.qa_gates import BLOCKING_GATES, all_passed

    for blocking in ("safety", "vision_qa", "spec", "phash"):
        verdicts = {
            "spec": {"passed": True},
            "phash": {"passed": True},
            "vision_qa": {"passed": True},
            "aesthetic": {"passed": True},
            "safety": {"passed": True},
            "compliance": {"passed": True},
        }
        verdicts[blocking] = {"passed": False}
        refused = [
            g
            for g in BLOCKING_GATES
            if verdicts[g].get("passed") is not True or verdicts[g].get("skipped")
        ]
        assert refused == [blocking], blocking
        assert all_passed(verdicts) is False, blocking
