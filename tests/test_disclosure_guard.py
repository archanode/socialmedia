"""
REQ-002 across all three platforms, at both enforcement points.

Two halves, on purpose
----------------------
The BUILDER half (this file's first section) proves a non-disclosing payload
cannot be constructed. The GUARD half (added by task 3) proves that even a
payload assembled by hand, bypassing the builders entirely, is refused before
any platform call.

Neither half makes the other redundant. A builder can only constrain callers
who use it; a guard can only reject what somebody already built. REQ-002 says
EVERY published item, and the only way to make that structural rather than
diligent is to close both ends.

The asymmetry between platforms is evidence-shaped, not preference-shaped:

  instagram  `isAiGenerated` is documented to cover feed posts, Reels, Stories
             and carousels `[CITED]`. Nothing is gated -- we know it works.
  tiktok     `video_made_with_ai` is documented `[CITED]` for video. Whether it
             applies to PHOTO carousels is unconfirmed (A2), so photo posts are
             refused until an observation says otherwise.
  facebook   Meta documents `provenance_info` on the Page /photos edge `[V]`,
             but whether ZERNIO forwards it is `[M]` and unobserved. So every
             Facebook publish is refused until a probe row exists.

That last one is the point of the whole design: a field existing in a vendor's
documentation is not the same claim as the field working on our path, and this
project's evidence discipline does not let the second be inferred from the
first.
"""

from __future__ import annotations

import pytest

from connectors.payload_builders import (
    build_facebook_post_info,
    build_instagram_post_info,
    build_tiktok_post_info,
)
from connectors.ports import PlatformError

PHOTO = {"type": "image", "url": "https://example.supabase.co/storage/v1/object/public/a.jpg"}


def _build_tiktok(**overrides):
    return build_tiktok_post_info(privacy_level="SELF_ONLY", **overrides)


def _build_instagram(**overrides):
    return build_instagram_post_info(**overrides)


def _build_facebook(**overrides):
    return build_facebook_post_info(
        media_items=[PHOTO], disclosure_confirmed=True, **overrides
    )


#: (platform, builder, the field name the override goes in under)
BUILDERS = (
    ("tiktok", _build_tiktok, "video_made_with_ai"),
    ("instagram", _build_instagram, "isAiGenerated"),
)

#: Every falsy-or-wrong value a caller might reach for. `"true"` is in the list
#: deliberately: a string that LOOKS like the right answer is the value most
#: likely to slip through a truthiness check, and truthiness is exactly the
#: check REQ-002 must not be implemented with.
NOT_TRUE = (False, None, 0, "", "true", "false", 1)


# ===========================================================================
# TASK 2 -- the builder half: a non-disclosing payload cannot be CONSTRUCTED
# ===========================================================================


@pytest.mark.parametrize("platform,builder,field", BUILDERS)
def test_the_disclosure_flag_is_set_by_default(platform, builder, field):
    """No caller has to remember REQ-002. That is what 'invariant' means."""
    assert builder()[field] is True


@pytest.mark.parametrize("platform,builder,field", BUILDERS)
@pytest.mark.parametrize("attempt", NOT_TRUE)
def test_the_disclosure_flag_cannot_be_unset_or_falsified(
    platform, builder, field, attempt
):
    """
    Refused rather than ignored (`fake_tiktok.py:183-194`).

    Silently ignoring the override would leave a caller believing they turned
    disclosure off. They would be wrong, which is the safe direction -- but they
    would carry that wrong belief into whatever they did next, and the next
    thing might be a platform where ignoring it is not safe.
    """
    with pytest.raises(PlatformError) as exc:
        builder(**{field: attempt})
    assert field in str(exc.value)
    assert "REQ-002" in str(exc.value)


@pytest.mark.parametrize("platform,builder,field", BUILDERS)
def test_passing_the_flag_explicitly_true_is_permitted(platform, builder, field):
    """The rule refuses DISABLING it, not agreeing with it."""
    assert builder(**{field: True})[field] is True


def test_facebook_provenance_is_set_and_cannot_be_falsified():
    """
    Facebook's flag is NESTED, and the nesting is where a flat check goes wrong.

    `provenance_info.is_gen_ai` is not a top-level key, so a disclosure check
    written as `post_info.get(field) is True` against a flat field name would
    read `None` for a perfectly disclosed Facebook payload -- or worse, would be
    "fixed" by adding a flat `provenance_info` key that Meta ignores. Both
    enforcement points resolve the dotted path.
    """
    built = _build_facebook()
    assert built["provenance_info"]["is_gen_ai"] is True
    assert built["provenance_info"]["provenance_type"] == "C2PA"

    for attempt in ({"is_gen_ai": False, "provenance_type": "C2PA"}, {}, None, False, "yes"):
        with pytest.raises(PlatformError) as exc:
            _build_facebook(provenance_info=attempt)
        assert "REQ-002" in str(exc.value)


def test_facebook_is_refused_entirely_until_the_disclosure_probe_exists():
    """
    Absent and false `disclosure_confirmed` refuse identically.

    The operator's 2026-08-27 decision was explicit -- do NOT amend REQ-002 --
    so the honest state for a platform whose disclosure path is unobserved is
    'we do not publish there yet', not 'we publish and hope'.
    """
    for kwargs in ({}, {"disclosure_confirmed": False}, {"disclosure_confirmed": None}):
        with pytest.raises(PlatformError) as exc:
            build_facebook_post_info(media_items=[PHOTO], **kwargs)
        assert "REQ-002" in str(exc.value)
        assert "ai_disclosure" in str(exc.value)


def test_tiktok_photo_is_refused_until_the_photo_disclosure_probe_exists():
    """
    Assumption A2, refused closed.

    `video_made_with_ai` is named for video. Sending it on a photo carousel and
    assuming it disclosed would be exactly the [M]-laundered-into-fact move
    CLAUDE.md names as this project's most likely cause of death -- the system
    would go on believing its photo posts were disclosed.
    """
    with pytest.raises(PlatformError) as exc:
        build_tiktok_post_info(privacy_level="SELF_ONLY", media_type="photo")
    assert "REQ-002" in str(exc.value)
    assert "A2" in str(exc.value) or "photo" in str(exc.value)

    permitted = build_tiktok_post_info(
        privacy_level="SELF_ONLY",
        media_type="photo",
        disclosure_confirmed_for_photo=True,
    )
    assert permitted["video_made_with_ai"] is True
    assert permitted["media_type"] == "photo"
    assert permitted["photo_cover_index"] == 0
    # Video-only fields are omitted rather than sent as False on a photo post.
    assert "allow_duet" not in permitted
    assert "allow_stitch" not in permitted


def test_tiktok_legal_confirmations_are_always_set_and_cannot_be_unset():
    """
    `content_preview_confirmed` / `express_consent_given` are TikTok's legal
    requirements `[CITED]`, not our policy -- so they are not ours to omit.
    """
    built = _build_tiktok()
    assert built["content_preview_confirmed"] is True
    assert built["express_consent_given"] is True
    for field in ("content_preview_confirmed", "express_consent_given"):
        with pytest.raises(PlatformError) as exc:
            _build_tiktok(**{field: False})
        assert field in str(exc.value)


def test_instagram_carousel_must_be_a_flat_array():
    """
    `[CITED]` Zernio documents a flat `mediaItems` array; `children` is Meta's.

    Instagram is the platform most likely to be built against Meta's own Graph
    API docs by mistake, since it is the one where both surfaces exist.
    """
    built = build_instagram_post_info(media_items=[PHOTO, PHOTO])
    assert built["mediaItems"] == [PHOTO, PHOTO]
    assert built["isAiGenerated"] is True

    with pytest.raises(PlatformError):
        build_instagram_post_info(media_items={"children": [PHOTO]})
    with pytest.raises(PlatformError):
        build_instagram_post_info(media_items=[{"type": "image"}])


def test_instagram_content_type_is_omitted_unless_it_is_a_story():
    """`contentType` is Story-only `[CITED]`; feed and Reels omit it."""
    assert "contentType" not in build_instagram_post_info()
    assert build_instagram_post_info(content_type="story")["contentType"] == "story"
