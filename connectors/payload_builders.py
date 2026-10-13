"""
Per-platform `post_info` builders. REQ-002, REQ-029 and REQ-032 made structural.

What this module is for
-----------------------
`publish/guard.py` REFUSES a non-compliant payload. This module refuses to
BUILD one. The two are not redundant: a guard can only reject what a caller
already assembled, and by then the caller believes they have a payload. Here
the invariant fails at the moment somebody tries to violate it, in the place
where they would otherwise be typing `privacy_level="PUBLIC_TO_EVERYONE"`.

`connectors/fakes/fake_tiktok.py:165-207` set this pattern -- validate the
enum, refuse the override that would unset the invariant, cite the requirement
in the message -- and this module is the grounded, three-platform version of it.

The three invariants and where each one lands
---------------------------------------------
  REQ-002  disclosure is ALWAYS set. Every builder sets its platform's flag to
           True and refuses an override to anything else. Absent and
           present-but-false are refused IDENTICALLY: treating a present False
           as "the caller decided" would make the invariant a default, and
           treating an absent field as "nothing to disclose" would make it
           opt-in. It is neither.

  REQ-029  never a Facebook link post. `build_facebook_post_info` refuses a
           payload whose MEDIUM is a link, and refuses a payload with no media
           at all -- text-only and link-only Facebook posts are structurally
           unbuildable. A URL inside caption TEXT is fine; that is a caption
           that mentions a URL, not a link post.

  REQ-032  TikTok visibility is pinned SELF_ONLY until D-32's probe passes.
           Passing flips a stored flag, NOT a code path -- so the builder takes
           the probe result as an argument rather than reading the enum from
           config or branching on an environment.

Why the probe arguments are booleans and not a database connection
------------------------------------------------------------------
These builders stay conn-free on purpose. `publish/guard.py` is the
authoritative, DB-backed layer: it reads `capability_probes` AT CALL TIME and
owns the refusal that actually stops a publish. A builder that opened its own
connection would be a second place the probe is read, with its own caching
question and its own opportunity to disagree with the guard.

Instead the guard exports `capability_probe_passed(conn, platform, capability,
media_type)`, and plan 02-08's production wiring calls it inside
`ops/submit.py` and passes the resulting booleans in here. One read, one
answer, two enforcement points that cannot disagree because only one of them
looked.

Evidence discipline
-------------------
Every field vocabulary below carries its provenance tag inline, per
CLAUDE.md's rule that tags survive every hop. `[CITED]` means transcribed from
the named source on the named date. `[V]` means verified against a primary
source. `[M]` means a claim the system tests rather than a fact -- and nothing
in this file is permitted to quietly become a fact by being repeated. Zernio's
audited-client claim and its pricing are `[M]` and stay `[M]`.

The names are also NOT interchangeable across tracks: `is_aigc` belongs to
TikTok's direct API (the `connectors/tiktok_oauth.py` track), `video_made_with_ai`
belongs to the Zernio bridge. Mixing them produces a payload that discloses
nothing on the path it is actually sent down.
"""

from __future__ import annotations

from typing import Any

from connectors.ports import PlatformError

__all__ = [
    "FACEBOOK_PROVENANCE_TYPES",
    "INSTAGRAM_FIELDS",
    "LINK_MEDIUM_KEYS",
    "PRIVACY_LEVELS",
    "SELF_ONLY",
    "TIKTOK_FIELDS",
    "build_facebook_post_info",
    "build_instagram_post_info",
    "build_tiktok_post_info",
]


# ---------------------------------------------------------------------------
# Vocabularies, as module-level tuples so tests parametrize over them and the
# evidence tag travels with the value (`fake_tiktok.py:74-96` precedent).
# ---------------------------------------------------------------------------

#: `[V]` TikTok's own privacy enum, transcribed by SPIKE-002 from
#: developers.tiktok.com and corroborated in D-30 against
#: docs.zernio.com/platforms/tiktok (fetched 2026-08-27).
PRIVACY_LEVELS = (
    "PUBLIC_TO_EVERYONE",
    "MUTUAL_FOLLOW_FRIENDS",
    "FOLLOWER_OF_CREATOR",
    "SELF_ONLY",
)

#: The only value permitted before D-32's probe row exists. Named rather than
#: written as a literal in three places, because the whole point of REQ-032 is
#: that this value is a decision and not a spelling.
SELF_ONLY = "SELF_ONLY"

#: D-49: the AI disclosure Facebook publishes carry in the caption, because the
#: provider exposes no structured field for it (WINDOWS #17).
#:
#: RESTATED from `publish/guard.py`, not imported, for exactly the reason
#: PRIVACY_LEVELS above is restated: the guard must not import from the layer it
#: guards, or it can be disarmed by editing that layer. Two copies is the
#: deliberate cost, and the drift is caught rather than hoped away —
#: `tests/test_disclosure_guard.py::test_the_caption_marker_does_not_drift`,
#: the same treatment `tests/test_visibility_probe.py` gives PRIVACY_LEVELS.
AI_DISCLOSURE_CAPTION_MARKER = "made with ai"
CAPTION_KEY = "caption"

#: `[CITED]` docs.zernio.com/platforms/tiktok, fetched 2026-08-27. Field names
#: cross-verified against CONTEXT.md D-30's independently-recorded list.
#:
#: `video_made_with_ai` is documented as OPTIONAL by Zernio. REQ-002 makes it
#: mandatory here -- an invariant outranks a vendor's default.
#:
#: `[M]` whether `video_made_with_ai` applies when `media_type="photo"` is
#: UNCONFIRMED (02-RESEARCH Assumption A2 / CONTEXT Must Verify #2). The field's
#: name is video-scoped and TikTok's docs are silent on photo-mode
#: applicability. This builder refuses photo posts until an `ai_disclosure`
#: probe row for `('tiktok', 'photo')` says otherwise -- refuse-closed, because
#: REQ-002 says EVERY published item and a photo we cannot disclose is one we
#: cannot publish.
TIKTOK_FIELDS = (
    "privacy_level",
    "allow_comment",
    "allow_duet",              # videos only
    "allow_stitch",            # videos only
    "video_made_with_ai",      # REQ-002 disclosure flag on the Zernio track
    "media_type",              # photo carousels
    "photo_cover_index",       # photo carousels, 0-indexed
    "draft",                   # True sends to Creator Inbox instead of publishing
    "commercialContentType",   # "none" | "brand_organic" | "brand_content"
    "content_preview_confirmed",  # REQUIRED -- TikTok legal requirement
    "express_consent_given",      # REQUIRED -- TikTok legal requirement
)

#: `[CITED]` docs.zernio.com/platforms/instagram, fetched 2026-08-27.
#: `isAiGenerated` is documented to cover "feed posts, Reels, Stories, and
#: carousels" -- i.e. photos too, which is why Instagram needs no photo probe
#: where TikTok does.
#:
#: `mediaItems` is a FLAT array of `{type, url}` dicts, up to 10 mixed
#: image/video items. NOT a nested `children` wrapper -- that is Meta's own
#: Graph API carousel shape, and reaching for it here is the natural mistake
#: for anyone who has used the Graph API directly. Validated below.
INSTAGRAM_FIELDS = (
    "contentType",   # "story" for Stories; omitted for feed/reels
    "shareToFeed",   # Reel-specific
    "isAiGenerated",  # REQ-002 disclosure flag
    "firstComment",  # feed posts / carousels only
    "mediaItems",
)

#: `[V]` developers.facebook.com Graph API Reference, Page `/photos` edge,
#: fetched 2026-08-27 and read twice with consistent results. When
#: `provenance_info` is present, `is_gen_ai` and `provenance_type` are both
#: REQUIRED sub-fields.
#:
#: `[V-negative]` Facebook Reels/video documents NO provenance parameter at all
#: -- the full writable-parameter lists for the `/videos` edge and the Reels
#: finish phase contain none. For video, Meta's labeling runs on automatic
#: C2PA/IPTC manifest detection plus an in-app toggle, neither reachable from a
#: server-side publish call.
#:
#: `[M]` whether ZERNIO forwards `provenance_info` is unconfirmed -- Zernio's
#: Facebook docs expose no provenance field. Meta having the field does not by
#: itself satisfy REQ-002 on our path. Per the operator's 2026-08-27 decision
#: (REQ-002 NOT amended), the field is wired here AS IF forwarded, so the day
#: Zernio confirms pass-through only a flag changes -- and until it is observed
#: working, the guard refuses the Facebook publish rather than publishing
#: undisclosed.
FACEBOOK_PROVENANCE_TYPES = (
    "C2PA",
    "IPTC",
    "EXPLICIT",
    "INVISIBLE_WATERMARK",
    "C2PA_METADATA_EDITED",
    "IPTC_METADATA_EDITED",
    "PAIGM_CLASSIFIER",
    "NONE",
)

#: `C2PA` is the value we send, and it is not an arbitrary pick from the enum
#: above: REQ-002 already requires a C2PA manifest be embedded in the asset at
#: generation time, so declaring `C2PA` is a claim we can actually back with the
#: bytes. Declaring `EXPLICIT` would say a human self-declared it; `NONE` would
#: say there is no provenance at all. Both would be false.
FACEBOOK_PROVENANCE_TYPE = "C2PA"

#: Top-level keys that make the post's MEDIUM a link rather than media. REQ-029:
#: Facebook is a redistribution channel for Reels and native media; a link post
#: is a different product with different distribution, and the locked project
#: decision is that we never make one.
#:
#: Checked at the TOP level only, deliberately. `url` also appears INSIDE each
#: item of a `mediaItems` array, where it is the media's own address and is
#: exactly what we do want. The distinction between "this post is a link" and
#: "this post's image lives at a URL" is structural, not textual.
LINK_MEDIUM_KEYS = ("link", "url", "link_attachment", "linkUrl")

# A note on captions, because REQ-029 turns on the distinction: the caption key
# name is UNCONFIRMED for every platform (Zernio's docs fetched 2026-08-27 name
# the field lists above but not the caption/message field). Whatever it is
# called, it rides through `**overrides` as an opaque passenger and nothing in
# this module branches on its CONTENT. A URL inside caption text is therefore
# never a link medium -- it is a caption that mentions a URL, which is a
# different post from a link post, and the LINK_MEDIUM_KEYS check above is
# structural precisely so no regex ever has to decide that question.

# Sentinel distinguishing "the caller passed nothing" from "the caller passed
# None". For `privacy_level` those must be refused identically, and both must be
# refused rather than defaulted -- but the message is clearer when the builder
# knows which happened.
_ABSENT = object()


def _refuse(message: str) -> PlatformError:
    """
    Every refusal in this module is a `PlatformError` citing its requirement.

    `PlatformError` rather than `ValueError` because `connectors/ports.py`
    defines it as the typed rejection the publish path already catches, and a
    builder refusal and an adapter refusal are the same class of event to the
    caller: this payload is not publishable.

    The code is `invalid_param` -- SINGULAR
    `[V] developers.tiktok.com/doc/content-posting-api-reference-direct-post,
    fetched 2026-08-27; 02-RESEARCH Common Pitfalls #4]`. It was `invalid_params`
    until plan 02-04 corrected the placeholder this module had copied from
    `fake_tiktok.py`. The ENVELOPE around the code is still not claimed.
    """
    return PlatformError(message, payload={"error": {"code": "invalid_param"}})


def _reject_disclosure_override(
    overrides: dict[str, Any], field: str, platform: str
) -> None:
    """
    REQ-002: the flag may be passed explicitly True. It may not be passed anything else.

    Absent is fine here (the builder sets it); present-and-not-True is refused.
    Refused rather than ignored, so a caller who believes they turned disclosure
    off finds out that they did not -- the `fake_tiktok.py:183-194` rule.
    """
    if field in overrides and overrides[field] is not True:
        raise _refuse(
            f"{field} cannot be unset or falsified for {platform} "
            f"(got {overrides[field]!r}) -- REQ-002 requires the AI-disclosure "
            f"flag on EVERY published item. Non-disclosure is the only documented "
            f"distribution penalty in this space [V]: no platform penalizes "
            f"content for BEING AI-generated, TikTok penalizes hiding it."
        )


# ---------------------------------------------------------------------------
# TikTok (via the Zernio bridge)
# ---------------------------------------------------------------------------


def build_tiktok_post_info(
    *,
    privacy_level: Any = _ABSENT,
    media_type: str | None = None,
    public_visibility_verified: bool = False,
    disclosure_confirmed_for_photo: bool = False,
    **overrides: Any,
) -> dict:
    """
    The Zernio TikTok `post_info`. Pinned SELF_ONLY until D-32's probe passes.

    `privacy_level` has NO default and an absent value is refused rather than
    filled in. A default of `SELF_ONLY` would look safe and would be worse:
    REQ-032's cap is a decision, and a builder that quietly makes the decision
    for a caller who forgot to make it has turned an invariant into a
    convenience. `[edge REQ-032/empty]`

    `public_visibility_verified` comes from
    `publish.guard.capability_probe_passed(conn, "tiktok", "public_visibility")`.
    It is a STORED FLAG, which is what D-32 requires -- "passing flips a stored
    flag, not a code path". The failure this guards against is silent: TikTok's
    published rule is that unaudited clients' content is restricted to private
    viewing `[V]`, Zernio's claim to be an audited client is `[M]` vendor
    marketing, and a 200 response cannot tell you which one happened.

    `disclosure_confirmed_for_photo` likewise comes from an `ai_disclosure`
    probe for `('tiktok', 'photo')`. Until it exists, a photo post is refused:
    `video_made_with_ai` is named for video and REQ-002 says EVERY item, so a
    photo we cannot prove discloses is a photo we do not publish (A2).
    """
    if privacy_level is _ABSENT or privacy_level is None:
        raise _refuse(
            "privacy_level is required and is never defaulted -- REQ-032 caps "
            "TikTok visibility at SELF_ONLY until D-32's probe passes, and a "
            "builder that picked a level for you would be making that decision "
            f"on your behalf. Pass one of {PRIVACY_LEVELS}."
        )
    if privacy_level not in PRIVACY_LEVELS:
        raise _refuse(
            f"invalid privacy_level {privacy_level!r}; expected one of "
            f"{PRIVACY_LEVELS} [V, developers.tiktok.com via SPIKE-002]"
        )
    if privacy_level != SELF_ONLY and not public_visibility_verified:
        raise _refuse(
            f"privacy_level {privacy_level!r} is refused: no "
            f"('tiktok','public_visibility') capability_probes row exists, so "
            f"REQ-032/D-32 pins visibility to {SELF_ONLY}. TikTok restricts all "
            f"content from unaudited clients to private viewing [V]; the claim "
            f"that the bridge's client is audited is [M] vendor marketing, and a "
            f"200 response cannot distinguish a public post from a silently "
            f"private one. Record the probe with `python -m ops.record_probe "
            f"--platform tiktok --capability public_visibility --evidence ...` "
            f"AFTER observing a post publicly visible from a logged-out view."
        )

    _reject_disclosure_override(overrides, "video_made_with_ai", "tiktok")

    is_photo = str(media_type).strip().lower() == "photo" if media_type else False
    if is_photo and not disclosure_confirmed_for_photo:
        raise _refuse(
            "a TikTok photo post is refused: no "
            "('tiktok','ai_disclosure','photo') capability_probes row exists. "
            "`video_made_with_ai` is named for video and TikTok's docs are "
            "silent on whether it applies to photo carousels (Assumption A2) -- "
            "so we cannot prove a photo post discloses, and REQ-002 requires "
            "disclosure on EVERY published item. Refuse-closed until observed."
        )

    # These two are documented REQUIRED by TikTok as legal requirements, not as
    # our own policy. An override that unsets one produces a payload the
    # platform is entitled to reject and that we would have no defence for
    # having sent, so it is refused for the same reason the disclosure flag is.
    # WR-08. `draft` belongs in this set and was the one left out. TIKTOK_FIELDS
    # documents it as "True sends to Creator Inbox instead of publishing": a
    # draft the bridge honours still answers 200 with a post id, so publications
    # records status='published' and a platform_post_id for a post nobody can
    # see. Not a disclosure field, but the same class of harm -- a row asserting
    # something about the world that is not true.
    if "draft" in overrides and overrides["draft"] is not False:
        raise _refuse(
            f"draft cannot be set (got {overrides['draft']!r}) -- True sends the "
            "post to the Creator Inbox instead of publishing it, while the "
            "response still carries a post id. A publication row would then "
            "describe a post that was never published."
        )

    for legal_field in ("content_preview_confirmed", "express_consent_given"):
        if legal_field in overrides and overrides[legal_field] is not True:
            raise _refuse(
                f"{legal_field} cannot be unset (got {overrides[legal_field]!r}) "
                f"-- TikTok documents it as a REQUIRED legal confirmation "
                f"[CITED docs.zernio.com/platforms/tiktok 2026-08-27]."
            )

    post_info: dict[str, Any] = {
        "privacy_level": privacy_level,
        "allow_comment": True,
        # REQ-002. Set here, not defaulted by the platform: Zernio documents the
        # field as optional and an optional invariant is not an invariant.
        "video_made_with_ai": True,
        "draft": False,
        "commercialContentType": "none",
        "content_preview_confirmed": True,
        "express_consent_given": True,
    }
    if is_photo:
        post_info["media_type"] = "photo"
        post_info["photo_cover_index"] = 0
    else:
        # `[CITED]` allow_duet / allow_stitch are documented as required for
        # VIDEOS ONLY, so they are omitted rather than sent as False on a photo
        # carousel -- sending an inapplicable field is how a payload starts
        # asserting things nobody meant.
        post_info["allow_duet"] = True
        post_info["allow_stitch"] = True
        if media_type:
            post_info["media_type"] = str(media_type).strip().lower()

    post_info.update(overrides)
    return post_info


# ---------------------------------------------------------------------------
# Instagram (via the Zernio bridge)
# ---------------------------------------------------------------------------


def _validate_media_items(media_items: Any, *, platform: str) -> list[dict]:
    """
    A flat list of `{type, url}` dicts. Not a `children` wrapper, not a bare URL.

    Zernio's carousel shape is a FLAT array `[CITED]`. Meta's own Graph API uses
    a nested `children` wrapper, so anyone arriving from the Graph API docs will
    reach for it -- and a nested payload would be silently accepted by a
    permissive builder and rejected by the bridge much later, on the far side of
    an upload. Caught here instead.
    """
    if isinstance(media_items, dict):
        raise _refuse(
            f"{platform} mediaItems must be a FLAT list of media dicts, not a "
            f"nested wrapper. Zernio documents a flat array [CITED]; the nested "
            f"`children` shape belongs to Meta's own Graph API and is not what "
            f"the bridge accepts."
        )
    if not isinstance(media_items, (list, tuple)):
        raise _refuse(
            f"{platform} mediaItems must be a list of "
            f"{{'type': ..., 'url': ...}} dicts, got {type(media_items).__name__}"
        )
    validated: list[dict] = []
    for index, item in enumerate(media_items):
        if not isinstance(item, dict):
            raise _refuse(
                f"{platform} mediaItems[{index}] must be a dict with 'type' and "
                f"'url', got {type(item).__name__}"
            )
        if "children" in item:
            raise _refuse(
                f"{platform} mediaItems[{index}] carries a nested 'children' "
                f"wrapper. Zernio's carousel shape is a FLAT array [CITED]."
            )
        missing = [k for k in ("type", "url") if not item.get(k)]
        if missing:
            raise _refuse(
                f"{platform} mediaItems[{index}] is missing required "
                f"{', '.join(missing)}"
            )
        validated.append(dict(item))
    return validated


def build_instagram_post_info(
    *,
    content_type: str | None = None,
    media_items: Any = None,
    first_comment: str | None = None,
    **overrides: Any,
) -> dict:
    """
    The Zernio Instagram `post_info`. `isAiGenerated` is always True.

    Instagram needs no disclosure probe: `isAiGenerated` is documented to cover
    "feed posts, Reels, Stories, and carousels" `[CITED]`, which is why this is
    the one platform of the three whose disclosure path is not gated on an
    observation. That asymmetry is evidence-shaped, not preference-shaped.

    `contentType` is omitted for feed and reels; it is only sent for Stories.

    `first_comment` lands in `firstComment` -- `[CITED]`
    docs.zernio.com/platforms/instagram lists the field for feed posts and
    carousels; it has NOT been observed on a live post through this bridge.
    D-71 (operator, 2026-09-11) moves the per-post install link out of caption
    text and into the first comment. The claim that a caption without an
    outbound link distributes better is `[M]` -- an operator-directed tactic
    under test, from a supplied growth guide, never a fact -- and the field
    itself fails SOFT downstream (`publish/orchestrator.py` retries a rejected
    payload once without it), because a comment is not worth losing a post
    over. What may NEVER ride along in it is the REQ-002 disclosure: the
    disclosure stays in the caption, where the guard checks it.
    """
    _reject_disclosure_override(overrides, "isAiGenerated", "instagram")

    post_info: dict[str, Any] = {"isAiGenerated": True}
    if content_type:
        post_info["contentType"] = str(content_type).strip().lower()
    if first_comment and str(first_comment).strip():
        post_info["firstComment"] = str(first_comment).strip()
    if media_items is not None:
        post_info["mediaItems"] = _validate_media_items(media_items, platform="instagram")

    if "mediaItems" in overrides:
        overrides = dict(overrides)
        overrides["mediaItems"] = _validate_media_items(
            overrides["mediaItems"], platform="instagram"
        )
    post_info.update(overrides)
    _check_instagram_media_count(post_info)
    return post_info


def with_instagram_audio(post_info: dict, audio: dict) -> dict:
    """
    An Instagram Reel payload with a catalogue track attached (2026-10-08).

    [CITED] docs.zernio.com/platforms/instagram: `audioConfiguration` --
    `{audioId, audioVolume, videoVolume}`, volumes 0-100 -- inside the Instagram
    platform entry's `platformSpecificData`, Reels only. Returns a NEW dict; the
    disclosure flag is re-asserted, never removed.
    """
    if not isinstance(audio, dict) or not str(audio.get("audioId") or "").strip():
        raise _refuse("an audioConfiguration needs an audioId")
    if str(post_info.get("contentType") or "").lower() == "story":
        raise _refuse("catalogue audio is Reels-only; this payload is a Story")
    out = dict(post_info)
    out["audioConfiguration"] = {
        "audioId": str(audio["audioId"]).strip(),
        "audioVolume": max(0, min(100, int(audio.get("audioVolume", 100)))),
        "videoVolume": max(0, min(100, int(audio.get("videoVolume", 100)))),
    }
    out["isAiGenerated"] = True
    return out


def with_instagram_audio_name(post_info: dict, name: str) -> dict:
    """
    An Instagram Reel payload whose own sound is NAMED (2026-10-13).

    [CITED] docs.zernio.com/platforms/instagram: `audioName` "Renames the Reel's
    own audio (replaces 'Original Audio'). Set at creation only." Reels only;
    works on Instagram-Login accounts, unlike catalogue audio. New dict;
    disclosure re-asserted.
    """
    if not str(name or "").strip():
        raise _refuse("an audioName needs a name")
    if str(post_info.get("contentType") or "").lower() == "story":
        raise _refuse("audioName is Reels-only; this payload is a Story")
    out = dict(post_info)
    out["audioName"] = str(name).strip()[:100]
    out["isAiGenerated"] = True
    return out


#: Instagram's carousel ceiling. `publish/upload.MAX_SLIDES` and migration 036's
#: CHECK hold the same number; restated rather than imported because this module
#: imports nothing from the publish package (it is the payload leaf both the
#: guard and the submit path depend on).
INSTAGRAM_MAX_MEDIA_ITEMS = 10


def _check_instagram_media_count(post_info: dict) -> None:
    """
    Two shapes the bridge would refuse AFTER the operator said yes. 2026-10-06.

    More than ten items is past Instagram's carousel ceiling. And a Story is ONE
    frame: a `contentType: story` payload carrying several items is either a
    carousel mislabelled as a Story or a Story with slides nobody will see, and
    the bridge's answer to either arrives on the far side of an approval --
    which is the worst place for a refusal, so it is made here instead.

    An Instagram payload with NO `mediaItems` is the single-asset path (the
    orchestrator passes the one URL separately) and is untouched.
    """
    items = post_info.get("mediaItems")
    if items is None:
        return
    if len(items) > INSTAGRAM_MAX_MEDIA_ITEMS:
        raise _refuse(
            f"instagram mediaItems carries {len(items)} items; a carousel "
            f"holds at most {INSTAGRAM_MAX_MEDIA_ITEMS}."
        )
    if str(post_info.get("contentType") or "").lower() == "story" and len(items) > 1:
        raise _refuse(
            f"instagram contentType 'story' with {len(items)} mediaItems: a "
            f"Story is one frame. A multi-image post is a feed carousel and "
            f"carries no contentType."
        )


# ---------------------------------------------------------------------------
# Facebook (via the Zernio bridge)
# ---------------------------------------------------------------------------


def _reject_link_medium(overrides: dict[str, Any], media_items: list[dict]) -> None:
    """
    REQ-029, checked before anything else can succeed.

    Two shapes are refused. A TOP-LEVEL `link`/`url` key makes the post itself a
    link post. A media item whose `type` is `link` does the same thing one level
    down. Neither is a judgement call about content -- both are the post's
    MEDIUM being a link, which is the thing the locked decision forbids.

    A URL inside caption text is untouched by this, and deliberately: that is a
    caption that mentions a URL, and Facebook renders it as text in a media
    post, not as a link preview card. The difference between the two is the
    whole content of REQ-029.
    """
    present = [key for key in LINK_MEDIUM_KEYS if key in overrides]
    if present:
        raise _refuse(
            f"REQ-029: a Facebook LINK POST cannot be built. Top-level "
            f"{', '.join(repr(k) for k in present)} makes the post's medium a "
            f"link. Facebook is a redistribution channel for native media "
            f"(cross-posted Reels and photos) -- 'no link posts' is a locked "
            f"project decision, not a preference. A URL inside the caption TEXT "
            f"is fine and is not this."
        )
    for index, item in enumerate(media_items):
        if str(item.get("type", "")).strip().lower() == "link":
            raise _refuse(
                f"REQ-029: mediaItems[{index}] has type 'link'. A link is not a "
                f"medium we publish to Facebook -- see the locked decision."
            )


def build_facebook_post_info(
    *,
    media_items: Any = None,
    disclosure_confirmed: bool = False,
    first_comment: str | None = None,
    **overrides: Any,
) -> dict:
    """
    The Facebook `post_info`. No media, no post. No link, ever. No undisclosed post.

    Three refusals, in this order and for this reason:

    1. REQ-029 first, so a link post is refused AS a link post rather than
       incidentally as an undisclosed one. The refusal a caller reads should be
       the rule they actually broke. `[edge REQ-029/ordering]`
    2. Media required. A Facebook post with no `mediaItems` is either text-only
       or link-only, and both are the thing REQ-029 forbids -- so "empty media"
       is not a validation nicety here, it is the same requirement approached
       from the other side. `[edge REQ-029/empty]`
    3. Disclosure. `provenance_info` is wired AS IF Zernio forwards it (the
       operator's 2026-08-27 decision: do NOT amend REQ-002), and the builder
       refuses unless `disclosure_confirmed` is True. That boolean comes from
       `publish.guard.capability_probe_passed(conn, "facebook", "ai_disclosure",
       media_type)` -- i.e. from an OBSERVATION that the disclosure worked on
       the wire, not from the field's existence in Meta's docs. Meta having the
       field `[V]` and the bridge forwarding it `[M]` are different claims, and
       only the second one decides whether our post is disclosed.

    Facebook Reels/video documents no provenance parameter at all `[V-negative]`.
    That does not soften this: it means video is the media type least likely to
    ever get a probe row, and REQ-002 says we do not publish what we cannot
    disclose.
    """
    if "mediaItems" in overrides:
        # CR-02. The pop used to be conditional on `media_items is None`, so a
        # caller passing BOTH lists had the positional one validated and the
        # override one published -- `post_info.update(overrides)` at the bottom
        # overwrote the validated list, and a Facebook LINK post came out of the
        # function documented as REQ-029's sole enforcement point. Two lists
        # means one of them is validated and the other is published, and nothing
        # in the call says which; there is no safe ranking, only a refusal.
        overrides = dict(overrides)
        supplied = overrides.pop("mediaItems")
        if media_items is not None and supplied is not media_items:
            raise _refuse(
                "pass media items EITHER as media_items= OR as mediaItems= in "
                "overrides, never both -- two lists means one of them is "
                "validated and the other is published."
            )
        media_items = supplied

    items = [] if media_items is None else _validate_media_items(
        media_items, platform="facebook"
    )

    _reject_link_medium(overrides, items)

    if not items:
        raise _refuse(
            "REQ-029: a Facebook post with no mediaItems cannot be built. A post "
            "with no media is text-only or link-only, and both are exactly what "
            "'never a Facebook link post' rules out. Facebook is a "
            "redistribution channel for native media."
        )

    if "provenance_info" in overrides:
        supplied = overrides["provenance_info"]
        # WR-01. BOTH sub-fields, not just the flag. Meta documents `is_gen_ai`
        # and `provenance_type` as required together when provenance_info is
        # present [V], and this override REPLACES the fully-formed object. A
        # half-object passes every check we own -- guard._disclosed and
        # fake_zernio._disclosed each resolve only is_gen_ai -- so it reaches
        # Meta undisclosed while publications.ai_disclosed records True. A
        # REQ-002 violation the forensic log calls compliant is worse than a
        # loud one.
        if (
            not isinstance(supplied, dict)
            or supplied.get("is_gen_ai") is not True
            or supplied.get("provenance_type") not in FACEBOOK_PROVENANCE_TYPES
        ):
            raise _refuse(
                "provenance_info must carry BOTH is_gen_ai=True and a "
                f"provenance_type from {FACEBOOK_PROVENANCE_TYPES} -- Meta "
                "documents both as REQUIRED when provenance_info is present "
                f"[V] (got {supplied!r}). REQ-002 requires the AI-disclosure "
                "flag on EVERY published item."
            )

    # D-49 (operator, 2026-09-01) replaces the probe requirement with a CAPTION
    # requirement. The builder half of REQ-002 exists so that a non-disclosing
    # payload cannot be CONSTRUCTED, not merely rejected later -- so this must
    # move in step with `publish/guard.py` or the two halves disagree about what
    # "disclosed" means, which is the WINDOWS #21 defect in a new place.
    #
    # `disclosure_confirmed` is retained and still defaults False, but it no
    # longer means "a probe row exists". It now means the caller has confirmed
    # the caption carries the disclosure. Kept rather than deleted because it is
    # the explicit acknowledgement that stops a caller reaching REQ-002's one
    # unobserved platform by accident.
    caption_text = overrides.get(CAPTION_KEY)
    caption_text = caption_text if isinstance(caption_text, str) else ""
    if AI_DISCLOSURE_CAPTION_MARKER not in caption_text.casefold():
        raise _refuse(
            f"REQ-002: this Facebook publish is refused because its caption does "
            f"not carry the AI disclosure. It must contain "
            f"{AI_DISCLOSURE_CAPTION_MARKER!r} (case-insensitive); got "
            f"{caption_text[:120]!r}. Zernio exposes no structured "
            f"AI-disclosure field for Facebook (WINDOWS #17, Open Question 2 "
            f"resolved NEGATIVE), so on this platform the CAPTION is the "
            f"disclosure mechanism -- there is no flag elsewhere covering for "
            f"it. `provenance_info` is still sent below because Meta documents "
            f"it [V] and it costs nothing to be right if Zernio ever forwards "
            f"it; it is simply not something we can prove arrives."
        )

    if not disclosure_confirmed:
        raise _refuse(
            "REQ-002: this Facebook publish is refused because the caller did "
            "not pass disclosure_confirmed=True. Since D-49 that flag asserts "
            "the CAPTION carries the disclosure (checked independently above), "
            "not that a capability_probes row exists. It is deliberately not "
            "defaulted: Facebook is the one platform whose structured "
            "disclosure field is unobserved on our path, and reaching it by "
            "accident is the thing this argument exists to prevent."
        )

    post_info: dict[str, Any] = {
        "mediaItems": items,
        # `[V]` Both sub-fields are REQUIRED when provenance_info is present.
        "provenance_info": {
            "is_gen_ai": True,
            "provenance_type": FACEBOOK_PROVENANCE_TYPE,
        },
    }
    if first_comment and str(first_comment).strip():
        # D-71 (operator, 2026-09-11): the per-post install link posts as the
        # FIRST COMMENT, not in the caption -- the operator's supplied growth
        # guide directs no outbound links in Facebook caption text, and the
        # distribution claim behind that is `[M]`, a tactic under test, never a
        # fact this module asserts. `firstComment` is `[CITED]` for Instagram
        # only; for Facebook it is UNOBSERVED even in Zernio's docs, so the
        # publish path treats a bridge rejection of this field as soft (retry
        # once without it, record the gap) rather than fatal. NOT a link post:
        # REQ-029 is about the post's MEDIUM, and a comment under a media post
        # is neither a top-level link key nor a link-typed media item --
        # `_reject_link_medium` above has already run against this payload.
        # The REQ-002 disclosure stays in the CAPTION, checked above; a
        # disclosure moved to a comment would be a disclosure the guard cannot
        # see and the platform may fold away.
        post_info["firstComment"] = str(first_comment).strip()
    post_info.update(overrides)
    return post_info
