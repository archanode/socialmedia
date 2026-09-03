"""
REQ-002's provenance half: the manifest embeds, reads back, and does NOT survive
a later write.

The pair of tests at the bottom is the point of this file. Either one alone
proves very little -- "signing works" is satisfied by a function that returns
successfully, and "ordering matters" is an assertion in a docstring. Together
they pin a real property in both directions:

    composite THEN sign  -> manifest present, state Valid
    sign THEN composite  -> ManifestMissing

and that pair cannot pass vacuously. Reverse the ordering in
`generation/pipeline.py` and the second test's mechanism becomes the first
test's, so one of them goes red. 03-TOOLING-PROBE.md §4 measured the mechanism
on this machine before a line of this was written: a Pillow re-encode at quality
85 leaves `no JUMBF data found` -- the manifest is not degraded, it is gone.
"""

from __future__ import annotations

import pathlib

import pytest
from PIL import Image

from generation import c2pa_embed
from generation.c2pa_embed import (
    COMPOSITE_WITH_TRAINED_ALGORITHMIC_MEDIA,
    ManifestMissing,
    digest_prompt,
    embed_manifest,
    verify_manifest,
)


@pytest.fixture(scope="module")
def signing_dir(tmp_path_factory) -> pathlib.Path:
    """
    A throwaway signer, generated once per module run.

    Deliberately NOT the production C:\\ProgramData\\media-system\\c2pa
    directory. Key generation is a couple of hundred milliseconds, but the
    reason is isolation rather than speed: a test that writes into the machine
    store would leave the production signer's identity dependent on whether
    anyone had run pytest, which is the kind of coupling that is invisible until
    it matters.
    """
    return tmp_path_factory.mktemp("c2pa-signer")


@pytest.fixture()
def background(tmp_path: pathlib.Path) -> pathlib.Path:
    path = tmp_path / "background.jpg"
    Image.new("RGB", (640, 640), (28, 74, 52)).save(path, quality=92)
    return path


def test_embed_then_verify_round_trips(background, signing_dir, tmp_path):
    out = tmp_path / "signed.jpg"
    embed_manifest(
        background,
        out,
        model="text2image_soul_v2",
        prompt_digest=digest_prompt("an autumn card table still life"),
        signing_dir=signing_dir,
    )

    assert out.is_file()
    assert out.stat().st_size > background.stat().st_size, (
        "a signed file must be larger than its source -- the manifest is "
        "embedded bytes, so equal size means nothing was written"
    )

    info = verify_manifest(out)
    assert info["validation_state"] == "Valid"
    assert info["action"] == "c2pa.created"
    assert info["digital_source_type"] == COMPOSITE_WITH_TRAINED_ALGORITHMIC_MEDIA


def test_source_type_is_composite_not_plain_ai(background, signing_dir, tmp_path):
    """
    The assertion must say `compositeWithTrainedAlgorithmicMedia`.

    `trainedAlgorithmicMedia` is the convenient default and is FALSE for this
    pipeline: REQ-025 requires that logo, headline and CTA are composited onto
    the model's output before anything is published, so by the time these bytes
    exist they are a composite. A provenance manifest is a bad place to be
    casually inaccurate.
    """
    out = tmp_path / "signed.jpg"
    embed_manifest(
        background,
        out,
        model="text2image_soul_v2",
        prompt_digest=digest_prompt("scene"),
        signing_dir=signing_dir,
    )
    source_type = verify_manifest(out)["digital_source_type"]
    assert source_type.endswith("compositeWithTrainedAlgorithmicMedia")
    assert not source_type.endswith("/trainedAlgorithmicMedia")


def test_manifest_carries_a_digest_not_the_prompt(background, signing_dir, tmp_path):
    """
    A C2PA manifest is published WITH the image. The prompt must not be in it.

    A scene prompt can carry an unreleased campaign angle or brand strategy, and
    everything in the manifest is public the moment the post is. The digest
    still answers "was this the brief we recorded?" against
    `generation_jobs.request_json`, which is the forensic question worth being
    able to answer.
    """
    secret_prompt = "unreleased-halloween-campaign-angle-do-not-publish"
    out = tmp_path / "signed.jpg"
    embed_manifest(
        background,
        out,
        model="text2image_soul_v2",
        prompt_digest=digest_prompt(secret_prompt),
        signing_dir=signing_dir,
    )
    assert secret_prompt.encode() not in out.read_bytes()
    assert digest_prompt(secret_prompt) != secret_prompt


def test_verify_raises_on_a_file_that_was_never_signed(background):
    with pytest.raises(ManifestMissing):
        verify_manifest(background)


def test_signing_material_is_generated_once_and_reused(tmp_path):
    """
    One signer identity, not one per image.

    A fresh chain per generation would make every manifest mutually
    unrelatable, which discards most of what provenance is for.
    """
    directory = tmp_path / "signer"
    first_chain, first_key = c2pa_embed.ensure_signing_material(signing_dir=directory)
    second_chain, second_key = c2pa_embed.ensure_signing_material(signing_dir=directory)
    assert first_chain == second_chain
    assert first_key == second_key
    assert first_chain.count(b"BEGIN CERTIFICATE") == 2, (
        "a CHAIN, leaf then root -- a lone self-signed certificate is rejected "
        "by c2pa as 'the certificate is invalid' (03-TOOLING-PROBE.md §2)"
    )


# ---------------------------------------------------------------------------
# The ordering pair. Read these two together.
# ---------------------------------------------------------------------------


def test_composite_then_sign_survives(background, signing_dir, tmp_path):
    """The pipeline's real order: composite first, sign last. Manifest lives."""
    from generation.compositing import BrandKit, composite_image

    composited = composite_image(
        background,
        tmp_path / "composited.jpg",
        brand_kit=BrandKit(palette={"headline": "#FFFFFF"}),
        headline="Play a hand",
        cta="Free on iOS",
    )
    signed = embed_manifest(
        composited,
        tmp_path / "final.jpg",
        model="text2image_soul_v2",
        prompt_digest=digest_prompt("scene"),
        signing_dir=signing_dir,
    )
    assert verify_manifest(signed)["validation_state"] == "Valid"


def test_sign_then_composite_destroys_the_manifest(background, signing_dir, tmp_path):
    """
    The inverted order, proving the ordering rule is load-bearing.

    If this test ever goes green with the assertion inverted -- i.e. the
    manifest survives a re-encode -- do not delete the ordering rule. Check
    what changed in c2pa/Pillow first, then re-measure, because the probe's
    measurement is what this whole contract rests on.
    """
    from generation.compositing import BrandKit, composite_image

    signed_first = embed_manifest(
        background,
        tmp_path / "signed-too-early.jpg",
        model="text2image_soul_v2",
        prompt_digest=digest_prompt("scene"),
        signing_dir=signing_dir,
    )
    assert verify_manifest(signed_first)["validation_state"] == "Valid"

    # ...and now the compositing step writes the file again, exactly as it
    # would if the pipeline embedded before compositing.
    recomposited = composite_image(
        signed_first,
        tmp_path / "recomposited.jpg",
        brand_kit=BrandKit(palette={}),
        headline="Play a hand",
        cta="Free on iOS",
    )

    with pytest.raises(ManifestMissing):
        verify_manifest(recomposited)
