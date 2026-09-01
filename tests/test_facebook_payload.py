"""
REQ-029: a Facebook link post is structurally unbuildable.

Why this file exists separately from the disclosure tests
---------------------------------------------------------
REQ-029 is the one Phase 2 invariant with NO platform-side enforcement behind
it. D-31 routes Facebook through Zernio, and Zernio's API will happily accept
whatever shape we send -- CONTEXT.md D-31 states the consequence plainly:
"REQ-029's 'never link posts' must be enforced in our own payload builder,
because Meta's API shape is no longer there to enforce it."

So these tests are the enforcement. Not a guard downstream, not a review
convention: the function that builds the payload refuses, and there is no other
way to build one.

Mutation discipline (CONTEXT "Established Patterns"): each test below was
confirmed to FAIL with its rule removed before being trusted green. A
regression test that has never failed is a guess.
"""

from __future__ import annotations

import pytest

from connectors.payload_builders import (
    LINK_MEDIUM_KEYS,
    build_facebook_post_info,
)
from connectors.ports import PlatformError

# One valid photo item, reused. The URL is a Supabase-Storage-shaped public URL
# (D-34/D-35) because that is what actually crosses this boundary.
PHOTO = {"type": "image", "url": "https://example.supabase.co/storage/v1/object/public/a.jpg"}


#: D-49: a Facebook caption must carry the AI disclosure or the builder refuses.
#: Defaulted here so each test breaks only the thing it means to break — a test
#: that fails on a missing disclosure while trying to assert something about link
#: rejection tells you nothing about link rejection.
DISCLOSED_CAPTION = "Deck reveal. Made with AI."


def _fb(**kw):
    """Build a Facebook payload that is valid apart from whatever the test breaks."""
    kw.setdefault("media_items", [PHOTO])
    kw.setdefault("disclosure_confirmed", True)
    kw.setdefault("caption", DISCLOSED_CAPTION)
    return build_facebook_post_info(**kw)


# ---------------------------------------------------------------------------
# REQ-029 -- the link post
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("link_key", LINK_MEDIUM_KEYS)
def test_rejects_link_post(link_key):
    """
    [edge REQ-029/adjacency] A top-level link/url key makes the medium a link.

    Parametrized over the whole vocabulary rather than testing `link` alone:
    the failure mode this protects against is someone spelling it `url` or
    `linkUrl` and getting a link post through a check written for one spelling.
    """
    with pytest.raises(PlatformError) as exc:
        _fb(**{link_key: "https://zarzilla.com/blog/post"})
    assert "REQ-029" in str(exc.value)


def test_rejects_a_media_item_whose_type_is_link():
    """The same violation one level down -- a link dressed as a media item."""
    with pytest.raises(PlatformError) as exc:
        _fb(media_items=[{"type": "link", "url": "https://zarzilla.com"}])
    assert "REQ-029" in str(exc.value)


@pytest.mark.parametrize("empty", [None, [], ()])
def test_rejects_empty_media_items(empty):
    """
    [edge REQ-029/empty] No media means text-only or link-only. Both are refused.

    This is not input validation wearing a requirement's name. A Facebook post
    with no media IS the class of post REQ-029 forbids, approached from the
    other side: the only things left to post are text and a link.
    """
    with pytest.raises(PlatformError) as exc:
        build_facebook_post_info(media_items=empty, disclosure_confirmed=True)
    assert "REQ-029" in str(exc.value)


def test_caption_url_permitted():
    """
    A URL inside caption TEXT is a caption that mentions a URL, not a link post.

    If this test ever starts failing because someone added a regex over caption
    text, that change is the bug -- REQ-029 is about the post's MEDIUM, and a
    builder that refused captions containing "https://" would be enforcing a
    rule nobody wrote while the actual rule stayed enforceable by spelling.
    """
    built = _fb(caption="new drop is live -- link in bio https://zarzilla.com. Made with AI.")
    assert "https://zarzilla.com" in built["caption"]
    assert built["mediaItems"] == [PHOTO]
    # And the medium is genuinely still media, not a link.
    assert not any(key in built for key in LINK_MEDIUM_KEYS)


def test_rejection_happens_at_build_time():
    """
    [edge REQ-029/ordering] No adapter, no guard, no connection, no Zernio call.

    The whole test module imports nothing from `publish/`, takes no database
    fixture, and constructs no adapter -- and the refusal still fires. That is
    the claim: a link post cannot reach the guard, because it cannot be built.
    """
    with pytest.raises(PlatformError):
        _fb(link="https://zarzilla.com")

    # Belt and braces: prove the refusal precedes the disclosure gate too, so
    # a caller who has not probed disclosure still gets told about REQ-029
    # rather than about REQ-002. The rule you broke should be the rule you read.
    with pytest.raises(PlatformError) as exc:
        build_facebook_post_info(
            media_items=[PHOTO],
            disclosure_confirmed=False,
            link="https://zarzilla.com",
        )
    assert "REQ-029" in str(exc.value)
    assert "REQ-002" not in str(exc.value)


# ---------------------------------------------------------------------------
# Shape validation -- the flat-array trap
# ---------------------------------------------------------------------------


def test_rejects_the_meta_graph_nested_children_wrapper():
    """
    Zernio's carousel shape is a FLAT array `[CITED]`; `children` is Meta's own.

    Anyone arriving from Meta's Graph API docs will reach for `children`, and a
    permissive builder would pass it through to be rejected by the bridge on the
    far side of an upload -- a failure that costs a round trip to diagnose.
    """
    with pytest.raises(PlatformError) as exc:
        _fb(media_items={"children": [PHOTO]})
    assert "flat" in str(exc.value).lower()

    with pytest.raises(PlatformError):
        _fb(media_items=[{"type": "image", "url": "https://x/a.jpg", "children": []}])


@pytest.mark.parametrize(
    "bad_item",
    [
        {"type": "image"},                      # no url
        {"url": "https://example.com/a.jpg"},   # no type
        {"type": "", "url": "https://x/a.jpg"},  # empty type
        "https://example.com/a.jpg",            # a bare string, not a dict
    ],
)
def test_rejects_malformed_media_items(bad_item):
    with pytest.raises(PlatformError):
        _fb(media_items=[bad_item])


def test_a_valid_photo_post_builds_with_provenance():
    """The happy path, so the refusals above are not vacuously true."""
    built = _fb()
    assert built["mediaItems"] == [PHOTO]
    assert built["provenance_info"]["is_gen_ai"] is True
    assert built["provenance_info"]["provenance_type"] == "C2PA"


# ---------------------------------------------------------------------------
# CR-02 -- the `**overrides` seam must not be able to outrun the validator
# ---------------------------------------------------------------------------


def test_a_mediaitems_override_cannot_smuggle_a_link_past_validation():
    """
    CR-02. Supplying BOTH `media_items=` and `mediaItems=` published the second
    list while validating the first.

    `media_items is None and "mediaItems" in overrides` meant the pop only ran
    when no positional list was given; with both supplied, `_validate_media_items`
    and `_reject_link_medium` ran against the photo, and the trailing
    `post_info.update(overrides)` then replaced it with the link. A Facebook link
    post -- the one shape REQ-029 exists to make unbuildable -- came out of the
    function whose docstring calls itself the sole enforcement point.
    """
    with pytest.raises(PlatformError) as exc:
        _fb(mediaItems=[{"type": "link", "url": "https://evil.example/article"}])
    assert "REQ-029" in str(exc.value) or "never both" in str(exc.value)


def test_two_media_lists_are_refused_rather_than_silently_ranked():
    """
    The general form. Two lists means one is validated and the other published,
    and no reading of the call tells you which. Refusing is the only answer that
    cannot be wrong; `**overrides` is the documented seam Phase 3's generator
    will use, so this is the shape that must hold before it has callers.
    """
    with pytest.raises(PlatformError) as exc:
        _fb(mediaItems=[PHOTO])
    assert "never both" in str(exc.value)


def test_a_mediaitems_override_alone_is_still_validated():
    """
    The seam stays usable -- overrides-only remains the supported call, and it
    goes through the same validator rather than around it.
    """
    built = build_facebook_post_info(
        disclosure_confirmed=True,
        caption=DISCLOSED_CAPTION,
        mediaItems=[PHOTO],
    )
    assert built["mediaItems"] == [PHOTO]

    with pytest.raises(PlatformError) as exc:
        build_facebook_post_info(
            disclosure_confirmed=True,
            mediaItems=[{"type": "link", "url": "https://zarzilla.com"}],
        )
    assert "REQ-029" in str(exc.value)


def test_a_provenance_override_must_carry_both_required_subfields():
    """
    WR-01. Meta documents `is_gen_ai` AND `provenance_type` as both REQUIRED when
    `provenance_info` is present [V]. The override check asserted only the first,
    so `provenance_info={'is_gen_ai': True}` replaced the fully-formed object with
    a half one.

    It passes every downstream check for the same reason it was built wrong:
    `publish/guard._disclosed` and `fake_zernio._disclosed` both resolve only
    `is_gen_ai`. So the payload reaches Meta missing a documented-required
    sub-field and either 4xxs, or is ignored while `publications.ai_disclosed`
    records True -- a REQ-002 violation the forensic log reports as compliant.
    """
    with pytest.raises(PlatformError) as exc:
        _fb(provenance_info={"is_gen_ai": True})
    assert "provenance_type" in str(exc.value)

    with pytest.raises(PlatformError):
        _fb(provenance_info={"is_gen_ai": True, "provenance_type": "made-up"})

    # The fully-formed override remains legal -- this refuses half-objects, not
    # the seam itself.
    built = _fb(provenance_info={"is_gen_ai": True, "provenance_type": "C2PA"})
    assert built["provenance_info"] == {"is_gen_ai": True, "provenance_type": "C2PA"}
