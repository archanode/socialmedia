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


# ---------------------------------------------------------------------------
# WR-08 -- present is not the same as valid
# ---------------------------------------------------------------------------


def test_a_mismatched_key_and_chain_are_refused_at_embed(
    background, tmp_path
):
    r"""
    WR-08. `embed_manifest` asserts the validation STATE, not just presence.

    MEASURED on this machine 2026-09-05 [V], and the measurement is the point:
    signing with a chain and a key that do not belong together SUCCEEDS. No
    exception from `sign_file`, no exception from `c2pa.Reader` -- the file
    reads back cleanly with `validation_state == 'Invalid'`, and
    `embed_manifest` used to discard exactly that value and return the path.
    The bytes then went to a bucket carrying provenance nothing can check,
    which is worse than carrying none: it asserts an origin.

    This state is reachable in production without anybody doing anything odd.
    IN-02 describes it: `ensure_signing_material` treats "both files present"
    as done, so losing one of the pair and regenerating over the other yields
    precisely this mismatch.
    """
    chain_a, _key_a = c2pa_embed._build_chain()
    _chain_b, key_b = c2pa_embed._build_chain()

    mismatched = tmp_path / "mismatched-signer"
    mismatched.mkdir()
    (mismatched / c2pa_embed.KEY_PATH.name).write_bytes(key_b)
    (mismatched / c2pa_embed.CHAIN_PATH.name).write_bytes(chain_a)

    with pytest.raises(ManifestMissing) as caught:
        embed_manifest(
            background,
            tmp_path / "mismatched.jpg",
            model="text2image_soul_v2",
            prompt_digest=digest_prompt("scene"),
            signing_dir=mismatched,
        )
    assert "Invalid" in str(caught.value)


def test_bytes_rewritten_after_signing_read_back_as_invalid_not_missing(
    background, signing_dir, tmp_path
):
    """
    The sharper half, and the reason presence was never the right test.

    `test_sign_then_composite_destroys_the_manifest` covers the case where the
    later write STRIPS the JUMBF box, and `verify_manifest` raises. But a write
    that leaves the box intact while breaking the hash binding -- measured here
    by flipping bytes deep in the image data -- reads back with no error at all
    and `validation_state == 'Invalid'`. That is the same event the ordering
    rule exists to prevent, reported as success.
    """
    signed = embed_manifest(
        background,
        tmp_path / "signed.jpg",
        model="text2image_soul_v2",
        prompt_digest=digest_prompt("scene"),
        signing_dir=signing_dir,
    )
    data = bytearray(signed.read_bytes())
    for index in range(len(data) - 400, len(data) - 100):
        data[index] ^= 0xFF
    tampered = tmp_path / "tampered.jpg"
    tampered.write_bytes(bytes(data))

    # Present and readable -- which is all the old check proved.
    info = verify_manifest(tampered)
    assert info["validation_state"] == "Invalid"
    assert info["digital_source_type"] == COMPOSITE_WITH_TRAINED_ALGORITHMIC_MEDIA
    assert info["validation_state"] not in c2pa_embed.VALID_STATES


def test_the_valid_state_check_is_exact_membership_and_fails_closed():
    r"""
    Pin the mechanism, not just the outcome.

    The tempting spelling is `if "Valid" not in state`. It happens to be
    correct for the two states this build returns -- `"Valid" in "Invalid"` is
    False, because of the capital V -- and it is correct by accident: a
    `.casefold()` anywhere in the chain, or a future repr of
    `ValidationState.Invalid`, turns it into a check that accepts the exact
    failure it was written to catch. Exact membership cannot acquire that bug.

    The other half is fail-closed-ness: `get_validation_state` is typed
    `Optional[str]`, and every state nobody has enumerated must be a refusal.
    `Trusted` is accepted so installing a real certificate one day does not
    start failing every embed.
    """
    assert c2pa_embed.VALID_STATES == frozenset({"Valid", "Trusted"})
    # A substring test would have to be written with care; membership does not.
    assert "valid" not in c2pa_embed.VALID_STATES
    assert "Invalid" not in c2pa_embed.VALID_STATES
    assert "ValidationState.Valid" not in c2pa_embed.VALID_STATES
    for unknown in ("None", "", "Unknown", "Otherwise"):
        assert unknown not in c2pa_embed.VALID_STATES


def test_a_valid_self_signed_manifest_is_still_not_platform_disclosure(
    background, signing_dir, tmp_path
):
    """
    The overclaim guard, in the other direction.

    Making `embed_manifest` fail-closed on the validation state must not turn
    `Valid` into a stronger claim than it is. A self-signed chain verifying
    against itself says the bytes have not changed since we signed them. It
    says nothing about any platform recognising the disclosure -- D-49's
    caption route remains the control REQ-002 actually relies on.
    """
    signed = embed_manifest(
        background,
        tmp_path / "still-not-disclosure.jpg",
        model="text2image_soul_v2",
        prompt_digest=digest_prompt("scene"),
        signing_dir=signing_dir,
    )
    info = verify_manifest(signed)
    assert info["validation_state"] == "Valid"
    assert info["platform_recognised_disclosure"] is None
