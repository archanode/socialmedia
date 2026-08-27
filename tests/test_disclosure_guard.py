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
from connectors.fakes.fake_zernio import DISCLOSURE_FIELDS as FAKE_DISCLOSURE_FIELDS
from connectors.ports import PlatformError
from ops.record_probe import record_probe
from publish.guard import (
    DISCLOSURE_FIELDS,
    CapabilityNotProbed,
    DisclosureNotProbed,
    DisclosureNotSet,
    PublishRefused,
    VisibilityNotProbed,
    enforce_publish_invariants,
)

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


# ===========================================================================
# TASK 3 -- the guard half: a hand-assembled payload is refused too
# ===========================================================================


def _enforce(conn, platform, post_info, *, content_item_id=701, channel_id=702):
    return enforce_publish_invariants(
        conn,
        content_item_id=content_item_id,
        channel_id=channel_id,
        platform=platform,
        post_info=post_info,
    )


def _last_refusal(conn):
    return conn.execute(
        "SELECT detail FROM events WHERE category = 'publish.refused' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]


@pytest.fixture()
def guarded(clean_b5_tables, clean_capability_probes):
    """Clean publications/events plus a known-empty probe table."""
    return clean_capability_probes


#: (platform, disclosure path, a payload that discloses correctly). The TikTok
#: entry pins SELF_ONLY so the visibility gate never fires and the disclosure
#: assertion is the only thing under test.
GUARDED_PLATFORMS = (
    ("instagram", "isAiGenerated", {"isAiGenerated": True}),
    (
        "tiktok",
        "video_made_with_ai",
        {"video_made_with_ai": True, "privacy_level": "SELF_ONLY"},
    ),
    (
        "facebook",
        "provenance_info.is_gen_ai",
        {
            "provenance_info": {"is_gen_ai": True, "provenance_type": "C2PA"},
            "mediaItems": [PHOTO],
        },
    ),
)


@pytest.mark.parametrize("platform,path,disclosing", GUARDED_PLATFORMS)
def test_rejects_missing_disclosure(guarded, platform, path, disclosing):
    """
    Absent, false, null, zero and the string "true" all refuse identically.

    Per platform, because the mapping is per platform and a guard that had been
    taught only Instagram's field would pass a TikTok payload that discloses
    nothing -- silently, since the field it looked for is absent from a correct
    TikTok payload too.
    """
    conn = guarded
    undisclosed = [
        {},
        {"caption": "no flag at all"},
    ]
    root = path.split(".")[0]
    for attempt in (False, None, 0, "true"):
        broken = dict(disclosing)
        if "." in path:
            leaf = path.split(".")[1]
            broken[root] = {leaf: attempt, "provenance_type": "C2PA"}
        else:
            broken[root] = attempt
        undisclosed.append(broken)

    for post_info in undisclosed:
        with pytest.raises(DisclosureNotSet) as exc:
            _enforce(conn, platform, post_info)
        # `disclosure_not_probed` is a DIFFERENT failure and must not be
        # mistaken for this one: it means the payload disclosed and the
        # MECHANISM is unproven. Here the payload itself does not disclose.
        assert exc.value.reason == "disclosure_not_set"


def test_a_flat_provenance_key_does_not_count_as_disclosure(guarded):
    """
    The nesting is load-bearing, and this is the mistake it invites.

    A flat `provenance_info: True` looks disclosed to any check written for a
    top-level field name. Meta would ignore it entirely -- `provenance_info` is
    an object whose `is_gen_ai` and `provenance_type` sub-fields are both
    REQUIRED `[V]` -- so the post would publish undisclosed while our own
    forensic log recorded a successful REQ-002 check.
    """
    conn = guarded
    for flat in (True, "true", {"is_gen_ai": "true"}, {"provenance_type": "C2PA"}):
        with pytest.raises(DisclosureNotSet) as exc:
            _enforce(conn, "facebook", {"provenance_info": flat, "mediaItems": [PHOTO]})
        assert exc.value.reason == "disclosure_not_set"


def test_facebook_disclosure_path(guarded):
    """
    Refused with no probe row; permitted with one plus `provenance_info`.

    Both directions, because only the pair proves the gate is a stored flag.
    The refusal is NOT about the payload -- it discloses correctly -- it is
    about the mechanism: Meta documents the field `[V]`, D-29 publishes through
    Zernio, and whether Zernio forwards it is `[M]` and unobserved. The
    operator's 2026-08-27 decision was to refuse rather than amend REQ-002.
    """
    conn = guarded
    disclosed = {
        "provenance_info": {"is_gen_ai": True, "provenance_type": "C2PA"},
        "mediaItems": [PHOTO],
    }

    with pytest.raises(DisclosureNotProbed) as exc:
        _enforce(conn, "facebook", disclosed)
    assert exc.value.reason == "disclosure_not_probed"
    assert _last_refusal(conn)["media_type"] == "photo"

    # Fail-closed by inheritance: the obvious `except DisclosureNotSet` catches
    # "we cannot prove the mechanism", exactly as it catches PlatformUnknown.
    assert isinstance(exc.value, DisclosureNotSet)
    assert isinstance(exc.value, CapabilityNotProbed)

    record_probe(
        conn,
        platform="facebook",
        capability="ai_disclosure",
        media_type="photo",
        evidence=(
            "Zernio forwarded provenance_info on post fb_123; the Page post "
            "showed Meta's AI-info label on 2026-09-04"
        ),
    )
    assert _enforce(conn, "facebook", disclosed) == "701:702"


def test_a_facebook_photo_probe_does_not_lift_facebook_video(guarded):
    """
    Meta's own docs split exactly here, so our gate does too.

    `provenance_info` is documented on the Page `/photos` edge `[V]` and appears
    in NO writable parameter list for `/videos` or the Reels finish phase
    `[V-negative]`. Letting a photo observation lift video would be inventing a
    generalization the primary source refuses to make.
    """
    conn = guarded
    record_probe(
        conn,
        platform="facebook",
        capability="ai_disclosure",
        media_type="photo",
        evidence="photo path observed working",
    )
    video_post = {
        "provenance_info": {"is_gen_ai": True, "provenance_type": "C2PA"},
        "mediaItems": [{"type": "video", "url": "https://x/a.mp4"}],
    }
    with pytest.raises(DisclosureNotProbed) as exc:
        _enforce(conn, "facebook", video_post)
    assert _last_refusal(conn)["media_type"] == "video"
    assert exc.value.reason == "disclosure_not_probed"


def test_a_mixed_facebook_carousel_needs_both_media_types_probed(guarded):
    """
    A mixed post is two claims, not one that is "probably fine".

    Probing only the photo half and publishing a mixed carousel would publish an
    undisclosed video inside a post we recorded as compliant.
    """
    conn = guarded
    mixed = {
        "provenance_info": {"is_gen_ai": True, "provenance_type": "C2PA"},
        "mediaItems": [PHOTO, {"type": "video", "url": "https://x/a.mp4"}],
    }
    record_probe(
        conn,
        platform="facebook",
        capability="ai_disclosure",
        media_type="photo",
        evidence="photo path observed working",
    )
    with pytest.raises(DisclosureNotProbed):
        _enforce(conn, "facebook", mixed)

    record_probe(
        conn,
        platform="facebook",
        capability="ai_disclosure",
        media_type="video",
        evidence="video path observed working too",
    )
    assert _enforce(conn, "facebook", mixed) == "701:702"


def test_tiktok_photo_refused_until_probed(guarded):
    """
    Assumption A2 at the guard. A TikTok VIDEO post needs no disclosure probe.

    The asymmetry is the evidence: `video_made_with_ai` is `[CITED]` for video,
    and only its photo-carousel applicability is unconfirmed. Gating video too
    would be caution dressed as evidence, and gating neither would be the
    laundering CLAUDE.md warns about.
    """
    conn = guarded
    photo_post = {
        "video_made_with_ai": True,
        "privacy_level": "SELF_ONLY",
        "media_type": "photo",
    }
    video_post = {"video_made_with_ai": True, "privacy_level": "SELF_ONLY"}

    # Video: no probe row anywhere, and it passes.
    assert _enforce(conn, "tiktok", video_post) == "701:702"

    with pytest.raises(DisclosureNotProbed) as exc:
        _enforce(conn, "tiktok", photo_post)
    assert exc.value.reason == "disclosure_not_probed"

    record_probe(
        conn,
        platform="tiktok",
        capability="ai_disclosure",
        media_type="photo",
        evidence="photo carousel 7412... showed TikTok's AI-generated label",
    )
    assert _enforce(conn, "tiktok", photo_post) == "701:702"


def test_instagram_needs_no_disclosure_probe(guarded):
    """
    `isAiGenerated` is documented to cover feed posts, Reels, Stories AND
    carousels `[CITED]` -- there is no unobserved media type to gate on, so
    Instagram publishes with an empty probe table. The asymmetry between the
    three platforms is evidence-shaped, not preference-shaped.
    """
    conn = guarded
    assert _enforce(conn, "instagram", {"isAiGenerated": True}) == "701:702"


def test_the_fake_and_the_guard_still_name_the_same_disclosure_field():
    """
    The drift check, re-asserted now that all three platforms are mapped.

    `connectors/fakes/fake_zernio.py` keeps an INDEPENDENTLY transcribed copy so
    its boundary re-check survives a caller who skipped the guard. Two copies is
    the cost; this is what keeps the cost from becoming a payload that passes
    one and fails the other.
    """
    assert set(DISCLOSURE_FIELDS) == {"instagram", "tiktok", "facebook"}
    for platform, field in DISCLOSURE_FIELDS.items():
        assert FAKE_DISCLOSURE_FIELDS[platform] == field, (
            f"publish/guard.py and connectors/fakes/fake_zernio.py disagree "
            f"about {platform}'s disclosure field"
        )


def test_the_reasons_are_machine_readable_strings():
    """
    A caller deciding "retry, page, or fix the payload" must branch on `reason`,
    never on the message -- `db/spend_guard.py`'s argument, and the reason a
    message reword must not become a production incident.
    """
    assert DisclosureNotSet.reason == "disclosure_not_set"
    assert DisclosureNotProbed.reason == "disclosure_not_probed"
    assert VisibilityNotProbed.reason == "visibility_not_probed"
    assert issubclass(DisclosureNotProbed, CapabilityNotProbed)
    assert issubclass(DisclosureNotProbed, DisclosureNotSet)
    assert issubclass(CapabilityNotProbed, PublishRefused)
    # Visibility is NOT a disclosure question -- keeping them separate is what
    # lets an operator page distinguish "silently private" from "undisclosed".
    assert not issubclass(VisibilityNotProbed, DisclosureNotSet)
