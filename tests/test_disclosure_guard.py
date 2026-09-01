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
             but whether ZERNIO forwards it is `[M]` and unobserved — Open
             Question 2 resolved NEGATIVE: no such field exists in Zernio's docs,
             dashboard or OpenAPI spec (WINDOWS #17). So the disclosure lives in
             the CAPTION, and both halves check for it (D-49, 2026-09-01).

That last one is the point of the whole design: a field existing in a vendor's
documentation is not the same claim as the field working on our path, and this
project's evidence discipline does not let the second be inferred from the
first.

D-49 did not weaken that. It answered it. From 2026-08-27 the honest response to
"we cannot prove Facebook disclosure arrives" was to refuse every Facebook
publish — correct, and it left the asset's largest audience (35K, against
Instagram's 1.9K) unreachable on a provider capability that does not exist and
was never going to. The caption is a disclosure mechanism we CAN prove arrives,
because we write it into the bytes ourselves.

It is also stricter than what it replaced: a probe row was recorded once and
trusted forever, while the caption is checked on every publish against the
payload about to go out. `provenance_info` is still sent — Meta documents it and
it costs nothing to be right if Zernio ever forwards it — so Facebook now
discloses twice, and the half we can guarantee is the one a human reads.
"""

from __future__ import annotations

import pytest

from connectors.payload_builders import (
    AI_DISCLOSURE_CAPTION_MARKER as builders_marker,
)
from connectors.payload_builders import (
    CAPTION_KEY as builders_caption_key,
)
from connectors.payload_builders import (
    build_facebook_post_info,
    build_instagram_post_info,
    build_tiktok_post_info,
)
from connectors.fakes.fake_zernio import DISCLOSURE_FIELDS as FAKE_DISCLOSURE_FIELDS
from connectors.ports import PlatformError
from ops.record_probe import record_probe
from publish.guard import (
    AI_DISCLOSURE_CAPTION_MARKER,
    CAPTION_KEY,
    DISCLOSURE_FIELDS,
    CapabilityNotProbed,
    DisclosureNotProbed,
    DisclosureNotSet,
    PublishRefused,
    VisibilityNotProbed,
    capability_probe_passed,
    enforce_publish_invariants,
)

PHOTO = {"type": "image", "url": "https://example.supabase.co/storage/v1/object/public/a.jpg"}


def _build_tiktok(**overrides):
    return build_tiktok_post_info(privacy_level="SELF_ONLY", **overrides)


def _build_instagram(**overrides):
    return build_instagram_post_info(**overrides)


def _build_facebook(**overrides):
    # D-49: the caption carries the disclosure on Facebook, so the builder
    # refuses without it. Defaulted so a test breaking `provenance_info` fails
    # on provenance, not on a missing caption it never meant to omit.
    overrides.setdefault("caption", "Deck reveal. Made with AI.")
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


def test_facebook_builder_refuses_without_disclosure_confirmed():
    """
    Absent and false `disclosure_confirmed` refuse identically.

    D-49 CHANGED WHAT THIS FLAG MEANS but not that it is required. It used to
    assert "a capability_probes row exists"; it now asserts "the caption carries
    the disclosure". It is still not defaulted, and deliberately so: Facebook is
    the one platform whose STRUCTURED disclosure field is unobserved on our path,
    so reaching it by accident is the thing this argument exists to prevent.

    A compliant caption is supplied here so the refusal under test is the flag,
    not the caption — the caption has its own test below.
    """
    for kwargs in ({}, {"disclosure_confirmed": False}, {"disclosure_confirmed": None}):
        with pytest.raises(PlatformError) as exc:
            build_facebook_post_info(
                media_items=[PHOTO], caption="Made with AI.", **kwargs
            )
        assert "REQ-002" in str(exc.value)


def test_facebook_builder_refuses_an_undisclosed_caption():
    """
    D-49, the builder half. A non-disclosing Facebook payload cannot be BUILT.

    The guard catches a hand-assembled payload; this catches one built through
    the sanctioned path. Neither makes the other redundant — a builder only
    constrains callers who use it, a guard only rejects what somebody already
    built, and REQ-002 says EVERY published item.
    """
    for caption in (None, "", "Deck reveal today.", "made with love"):
        kwargs = {} if caption is None else {"caption": caption}
        with pytest.raises(PlatformError) as exc:
            build_facebook_post_info(
                media_items=[PHOTO], disclosure_confirmed=True, **kwargs
            )
        assert "REQ-002" in str(exc.value)
        assert AI_DISCLOSURE_CAPTION_MARKER in str(exc.value)

    ok = build_facebook_post_info(
        media_items=[PHOTO], disclosure_confirmed=True, caption="Made with AI."
    )
    assert ok["provenance_info"]["is_gen_ai"] is True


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


#: The caption every Facebook publish must carry (D-49). Imported rather than
#: retyped -- a test asserting its own copy of the marker would pass while the
#: guard checked a different string, which is the two-spellings-of-one-fact
#: defect this project has already paid for three times.
_FB_DISCLOSED_CAPTION = f"Knock at the right moment. {AI_DISCLOSURE_CAPTION_MARKER}."

#: Facebook now carries the disclosure TWICE, and both are required.
#:
#: `provenance_info` is the structural flag Meta documents on the Page /photos
#: edge `[V]`. D-49 did NOT remove it, and the distinction matters: the open
#: question was only ever whether ZERNIO FORWARDS it, never whether it is the
#: right thing to send. Dropping it because the provider might discard it would
#: be exactly the "logic that hides or minimizes AI use" REQ-002 forbids, and it
#: would silently break the day Zernio adds the field.
#:
#: So: the flag is what we SEND, the caption is what a human READS, and the
#: caption is the half we can prove arrives. Belt and braces, on the one platform
#: where the mechanism is unobserved.
_FB_PROVENANCE = {"is_gen_ai": True, "provenance_type": "C2PA"}


def _fb(caption, items=None):
    """A Facebook payload that satisfies the structural flag, so the caption is what varies."""
    return {
        "provenance_info": dict(_FB_PROVENANCE),
        "caption": caption,
        "mediaItems": items if items is not None else [PHOTO],
    }


def test_the_caption_marker_does_not_drift():
    """
    The guard and the builder each hold their own copy. They must agree.

    Restated rather than imported on purpose — `publish/guard.py` must not import
    from `connectors/`, or the guard can be disarmed by editing the thing it
    guards. That is the same argument PRIVACY_LEVELS makes, and it gets the same
    treatment: two copies, and a test that fails the moment they diverge.

    Drift here is not cosmetic. If the builder required "made with ai" and the
    guard checked for something else, every Facebook publish would be refused by
    a guard reading a caption the builder had just correctly written — or worse
    in the other direction, the guard would pass a caption the builder never
    checked.
    """
    assert AI_DISCLOSURE_CAPTION_MARKER == builders_marker
    assert CAPTION_KEY == builders_caption_key


def test_facebook_requires_the_disclosure_in_the_caption(guarded):
    """
    D-49, both directions. The caption IS the REQ-002 mechanism on Facebook.

    REPLACES the probe gate. Until 2026-09-01 every Facebook publish was refused
    outright: Zernio exposes no structured AI-disclosure field (WINDOWS #17), and
    an unobserved mechanism cannot be trusted. That refusal was correct and it
    blocked the asset's PRIMARY channel and largest audience -- 35K followers
    against Instagram's 1.9K -- on a provider capability that does not exist.

    The operator's decision was to disclose in the caption instead. That is not
    a relaxation of REQ-002: the invariant requires that every item DISCLOSES and
    forbids hiding AI use, and a caption a human reads discloses at least as
    plainly as a boolean a human never sees. It is checked on EVERY publish
    against the bytes about to go out, where a probe row was recorded once and
    trusted forever.

    Both directions asserted, because only the pair proves it is a real gate
    rather than a comment.
    """
    conn = guarded
    undisclosed = _fb("Knock at the right moment.")
    with pytest.raises(DisclosureNotSet) as exc:
        _enforce(conn, "facebook", undisclosed)
    assert exc.value.reason == "disclosure_not_set"

    disclosed = _fb(_FB_DISCLOSED_CAPTION)
    assert _enforce(conn, "facebook", disclosed) == "701:702"


def test_facebook_caption_disclosure_is_case_insensitive(guarded):
    """
    "Made with AI" is how a human writes it; the check must not be brittle.

    A gate that accepted only one casing would be failed by correct content and
    would eventually be loosened by someone in a hurry -- which is how a REQ-002
    control gets removed for a reason that looks like a typo fix.
    """
    conn = guarded
    for caption in (
        "Made with AI",
        "made with ai",
        "MADE WITH AI",
        "Deck reveal today - Made with AI.",
    ):
        assert _enforce(conn, "facebook", _fb(caption)) == "701:702", caption


def test_facebook_refuses_a_missing_or_non_string_caption(guarded):
    """
    Absence must refuse, not pass by accident.

    The dangerous direction is a payload with NO caption key at all reaching a
    substring check and evaluating against something falsy without raising. On
    Facebook there is no flag elsewhere covering for it, so a silent pass here
    publishes undisclosed AI content to a 35K-follower page.
    """
    conn = guarded
    for bad in ({}, {"caption": None}, {"caption": 42}, {"caption": ""}):
        post = {"provenance_info": dict(_FB_PROVENANCE), "mediaItems": [PHOTO], **bad}
        with pytest.raises(DisclosureNotSet):
            _enforce(conn, "facebook", post)


def test_facebook_no_longer_needs_a_probe_row(guarded):
    """
    The probe requirement is GONE for Facebook, and that is deliberate.

    Recorded as a test rather than a comment because the old gate's absence is
    otherwise invisible: someone reading `guard.py` months from now sees a
    caption check and might "restore" the probe gate they remember, silently
    re-blocking the primary channel. With a disclosed caption and NO probe row
    of any kind, the publish must succeed.
    """
    conn = guarded
    assert not capability_probe_passed(conn, "facebook", "ai_disclosure", "photo")
    assert _enforce(conn, "facebook", _fb(_FB_DISCLOSED_CAPTION)) == "701:702"


def test_facebook_caption_gate_covers_every_media_type(guarded):
    """
    One caption, whole post -- unlike the probe gate it replaces.

    The old gate was per-media-type because Meta's docs split photo from video.
    The caption does not: it is one string attached to the whole post, so a mixed
    carousel is covered by one disclosure rather than needing two observations.
    That is a real simplification and it is asserted so it cannot be mistaken for
    an oversight.
    """
    conn = guarded
    video = {"type": "video", "url": "https://x/a.mp4"}
    for items in ([PHOTO], [video], [PHOTO, video]):
        assert _enforce(conn, "facebook", _fb(_FB_DISCLOSED_CAPTION, items)) == "701:702"

        with pytest.raises(DisclosureNotSet):
            _enforce(conn, "facebook", _fb("no disclosure here", items))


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
