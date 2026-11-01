"""
D-38: the CLI submit command. The REAL entry point, not a test shim.

    python ops/submit.py --asset my-brand --file C:\\clips\\hero.mp4 \\
        --kind video --caption "..." --channels @my_brand_ig

Why a CLI, and why the crash tests drive THIS
---------------------------------------------
D-38 picked a scriptable entry point specifically so the crash-injection tests
behind ROADMAP success criterion 2 exercise the real path rather than a rehearsal
of it. `run_submit(...)` below takes its connection, notifier, adapters and
upload step as parameters; `main()` supplies the production ones. A test supplies
fakes. Nothing else differs -- there is no test-only branch anywhere in the flow,
because a branch is exactly where the tested path and the real path start to
disagree.

Phase 3's generator later feeds this same function instead of a human (D-36), so
a hand-written post and a generated one travel identically. That is what makes
Phase 2 a rehearsal for the real thing rather than a demo of one case.

The single post_info construction site (plan 02-08)
----------------------------------------------------
`post_info_for()` below is the ONLY place this module builds an outbound
payload, and it builds nothing itself: it dispatches to
`connectors/payload_builders.py`. That is not tidiness, it is where three
invariants actually land on the production path.

`publish/guard.py` re-checks REQ-002's disclosure flag and REQ-032's privacy
level directly against whatever `post_info` it is handed, so those two survive a
caller who hand-assembled a dict. **REQ-029 has no such guard-level duplicate.**
"Never a Facebook link post" is enforced in exactly one place --
`build_facebook_post_info` -- so a submit path that assembled its own dict would
leave REQ-029 with no enforcement anywhere, and the gap would be invisible to
both the unit suite (the builder's own tests stay green) and to a live smoke
(Facebook is refused earlier, on the disclosure probe). That is precisely the
gap plan 02-08 was written to close, and
`tests/test_production_wiring.py::test_submit_path_calls_builder_per_platform`
is what keeps it closed: it fails if this dispatch is ever removed.

The builders' probe arguments are booleans, and they come from
`publish.guard.capability_probe_passed(conn, ...)` read HERE, at submit time.
One read of `capability_probes`, one answer, two enforcement points that cannot
disagree -- the builder refusing what the guard would allow, or the reverse, is
a class of bug this arrangement makes unrepresentable rather than unlikely.

What `main()` now wires (plan 02-08)
-------------------------------------
Both halves of the production wiring 02-01 deliberately left raising:
`production_adapters()` constructs one `ZernioPublisher` per (account, platform)
from `accounts.credential_ref`, and `publish.upload.upload_asset` is the default
upload step. 02-01's rule survives the wiring rather than being replaced by it --
a channel that cannot get a real adapter is REFUSED, never handed a placeholder
that might appear to work, because a "successful" submit through a placeholder is
how a post that never existed gets recorded and REQ-001's whole argument is that
the record and the world agree.

Both remain injectable, which is how the crash-injection tests drive this exact
function with fakes.
"""

from __future__ import annotations

import argparse
import dataclasses
import datetime as dt
import hashlib
import json
import logging
import pathlib
import sys
from typing import Any, Callable, Mapping, Sequence

# Running this as a SCRIPT (`python ops/submit.py`) puts `ops/` on sys.path
# rather than the repo root, so `from publish.orchestrator import ...` would fail
# with ModuleNotFoundError. Running it as a MODULE works without this. Both are
# supported deliberately, for the reason `ops/store_secret.py:36-45` gives: the
# script form is what an operator types, and a tool that only works when invoked
# the less obvious way is a tool that gets abandoned at the first error message.
_REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from db.client import get_conn  # noqa: E402  (imports follow the sys.path bootstrap)

# `notify`, never `notify.telegram`: an AST tripwire
# (`tests/test_paging.py::test_no_module_outside_the_notify_package_imports_the_
# telegram_transport`) asserts that nothing outside `notify/` depends on the
# transport, because the moment something does, swapping the adapter stops being
# "a transport change and nothing else" (D-10). `build_notifier()` is the
# composition root's factory and it FAILS CLOSED -- and its null fallback raises
# on `request_approval` rather than returning a fabricated yes, which is exactly
# the behaviour a publish path needs.
from notify import build_notifier  # noqa: E402
from connectors.payload_builders import (  # noqa: E402
    PRIVACY_LEVELS,
    SELF_ONLY,
    build_facebook_post_info,
    build_instagram_post_info,
    build_tiktok_post_info,
)
from connectors.ports import PlatformError  # noqa: E402
from connectors.zernio_client import ZernioPublisher  # noqa: E402
from db.client import log_event  # noqa: E402
from publish.guard import (  # noqa: E402
    AI_DISCLOSURE_CAPTION_MARKER,
    CAPABILITY_AI_DISCLOSURE,
    CAPABILITY_PUBLIC_VISIBILITY,
    DISCLOSURE_FIELDS,
    capability_probe_passed,
)
from ops.graduation import (  # noqa: E402
    DEMOTED_BY_SAFETY_GATE,
    UNATTENDED,
    autonomy_level_for,
    demote,
)
from publish.orchestrator import (  # noqa: E402
    ApprovalAlreadyDecided,
    ApprovalOutcome,
    ChannelResult,
    ChannelTarget,
    approve_and_begin,
    approve_and_begin_now,
    approve_and_publish_unattended,
    begin_intents_for_decided,
    publish_item,
)
from publish.upload import public_url_for, slide_key, upload_asset  # noqa: E402
from agents.hypotheses import PLATFORM_FORMATS, formats_for
from strategy.correlation import CATEGORICAL_COLUMNS, NESTED_COLUMNS  # noqa: E402
from config.story_types import NON_LEVELS, STORY_TYPES, default_for_kind  # noqa: E402

#: The columns a hand-written post must name. `story_type` (038) is optional:
#: it applies to video only, and an omitted one is recorded as `none` on a
#: still and `unspecified` on a video -- "not recorded", which is never scored
#: -- rather than chosen for the operator.
_REQUIRED_ATTRIBUTE_COLUMNS: tuple[str, ...] = tuple(
    column for column in CATEGORICAL_COLUMNS if column not in NESTED_COLUMNS
)

logger = logging.getLogger(__name__)

__all__ = [
    "AccountNotConfigured",
    "AmbiguousChannel",
    # Re-exported so the dashboard route and 07-02's auto-publish path can catch
    # the decision refusal by name from the same module they call, rather than
    # reaching past `ops.submit` into `publish.orchestrator` for one exception.
    "ApprovalAlreadyDecided",
    "AttributesIncomplete",
    "CAROUSEL_FORMAT",
    "CarouselMediaInvalid",
    "NoSelectedVariant",
    "PayloadChanged",
    "SubmitResult",
    "UnconfiguredAccount",
    "UnknownChannel",
    "UnsupportedPlatform",
    "VariantGateFailed",
    "VariantNotGated",
    "VariantNotGenerated",
    "VariantNotPublishable",
    "approval_payload_fingerprint",
    "build_post_info",
    "cmd_submit",
    "cmd_submit_variant",
    "main",
    "parse_attr_flags",
    "pending_approval_rows",
    "post_info_for",
    "production_adapters",
    "publish_approved_variant",
    "resolve_pending_approval",
    "run_submit",
    "submit_variant",
]

CONTENT_KINDS = ("image", "video")

#: Prefixes `--channels` accepts to disambiguate a handle used on more than one
#: platform, e.g. `instagram:@ginrummysuper`. Only these words are treated as a
#: qualifier: anything else before a colon is part of the handle, so a handle
#: that happens to contain a colon still resolves.
PLATFORM_HINTS = ("instagram", "facebook", "tiktok")

#: `content_items.kind` -> the media_type vocabulary `capability_probes` and the
#: payload builders use. Zernio and Meta say "image"; TikTok and the probe table
#: say "photo", and `publish/guard.py` normalises the same way. Written once
#: here rather than inline at each call site, because a submit path that mapped
#: it one way and the guard another would ask for a probe row nobody recorded
#: under that name -- a refusal with no reachable remedy.
MEDIA_TYPE_FOR_KIND = {"image": "photo", "video": "video"}

#: Platforms whose payload CANNOT be built by the minimal helper below, mapped
#: to the invariant that makes a minimal payload wrong. Not a to-do list: these
#: are refusals, and `connectors/payload_builders.py` is where a compliant
#: payload for them comes from.
BUILDER_REQUIRED_PLATFORMS = {
    "tiktok": "REQ-032/D-32 -- privacy_level must be present and is never defaulted",
    "facebook": "REQ-029 -- a post with no mediaItems is text-only or link-only",
}


class VariantNotPublishable(RuntimeError):
    """
    A pipeline-made item cannot be published as it stands.

    One base with four subclasses rather than four unrelated types, so
    `except VariantNotPublishable: refuse` is correct for every reason a variant
    can be unpublishable -- including reasons added later. Same inheritance
    argument as `db/spend_guard.SpendCapNotConfigured`: a caller who handles the
    obvious case must not be left with the dangerous one escaping.

    These RAISE rather than returning a refused `ChannelResult`, because they
    are properties of the ITEM. A payload refusal is per-channel and its
    siblings can still publish (D-40); an ungated variant is unpublishable
    everywhere, and reporting that as three per-channel refusals would bury the
    single fact under a fan-out.
    """

    #: Machine-readable refusal code, logged and consumed by the operator UI.
    reason = "variant_not_publishable"


class NoSelectedVariant(VariantNotPublishable):
    """No selected variant, or one with no bytes or no caption."""

    reason = "no_selected_variant"


class VariantNotGated(VariantNotPublishable):
    """`qa_json` is missing one of REQ-018's five gate verdicts."""

    reason = "qa_gates_incomplete"


class VariantGateFailed(VariantNotPublishable):
    """A gate ran and refused, or was skipped."""

    reason = "qa_gate_failed"


class VariantNotGenerated(VariantNotPublishable):
    """The media has no `generation_jobs` lineage -- D-50 forbids publishing it."""

    reason = "not_pipeline_generated"


class CarouselMediaInvalid(VariantNotPublishable):
    """
    A carousel's slides are not the publishable set the contract promises.

    2026-10-06. `content_variants.media_paths` must be 2..10 existing files with
    `media_paths[0] == asset_path`, on an image item whose calendar format is
    `carousel` -- and a `carousel` item without them is refused too, because it
    would otherwise publish as a single still wearing the carousel label (the
    attribute pollution the 2026-09-11 catalogue removal was about).
    """

    reason = "carousel_media_invalid"


#: The one multi-image format (`agents/hypotheses.PLATFORM_FORMATS`, Instagram
#: only, routable but unplannable).
CAROUSEL_FORMAT = "carousel"


class UnsupportedPlatform(ValueError):
    """No AI-disclosure field is known for this platform, so nothing may be built."""


class UnknownChannel(LookupError):
    """A requested channel handle does not exist on this asset."""


class AmbiguousChannel(LookupError):
    """
    One handle matches more than one channel on this asset.

    A brand legitimately uses the same @name on several platforms, so `channels`
    has no uniqueness constraint on (asset_id, handle) and should not gain one.
    That makes the ambiguity real rather than a data error, and it belongs to the
    caller: qualify the handle as `platform:handle`.

    Typed rather than a bare LookupError because the remedy is mechanical and a
    caller matching on message text is a caller that breaks when someone rewords
    a sentence -- the same reasoning as `AccountNotConfigured`.
    """


class AccountNotConfigured(RuntimeError):
    """
    A channel's account carries no usable Zernio `accountId`, so it gets no adapter.

    Typed rather than a bare RuntimeError because the operator's response is
    specific and mechanical -- put the accountId from the Zernio dashboard in
    `accounts.credential_ref` -- and a caller that has to match on message text
    is a caller whose behaviour changes when somebody rewords a sentence.
    """


@dataclasses.dataclass(frozen=True)
class SubmitResult:
    content_item_id: int
    content_uuid: str
    #: `None` when every requested channel was refused BEFORE the operator was
    #: asked. Paging a human to approve a post that cannot be built is asking
    #: them to authorise something that will not happen.
    approval: ApprovalOutcome | None
    results: list[ChannelResult]

    @property
    def published(self) -> list[ChannelResult]:
        return [r for r in self.results if r.status == "published"]

    @property
    def ok(self) -> bool:
        return bool(self.results) and all(r.status == "published" for r in self.results)


def build_post_info(platform: str, caption: str) -> dict:
    """
    The DB-FREE Instagram payload, for callers that have no connection to read.

    Plan 02-08 emptied this of its own dict literal: it now delegates to
    `connectors.payload_builders.build_instagram_post_info`, which is the single
    construction site. What survives is the narrow signature -- there is no
    `**overrides` parameter and no way to pass the disclosure field in, because
    `fake_tiktok.build_post_info` took overrides and then had to grow a guard
    refusing `is_aigc=False`; not offering the door at all is the stronger
    version of the same rule.

    Who still calls this, and why it is not `post_info_for`:
    `tests/test_publish_idempotency.py` drives `publish_item` directly on the
    recovery/replay paths, where no probe read is needed and no connection is in
    hand at the point the target is built. Instagram is the one platform whose
    payload needs neither a probe boolean nor media, so it is the one platform
    this can serve.

    TikTok and Facebook are refused OUTRIGHT rather than given a minimal
    payload, and that is a correctness rule, not tidiness. A minimal TikTok
    payload carries no `privacy_level`, so REQ-032's SELF_ONLY cap would be
    decided by the platform; a minimal Facebook payload carries no `mediaItems`,
    which is the text-or-link post REQ-029 forbids. For those two, "minimal" and
    "compliant" are mutually exclusive, so the only honest minimum is to refuse
    and name the function that reads the probes and can build one.
    """
    platform_key = str(platform).strip().lower()
    if platform_key in BUILDER_REQUIRED_PLATFORMS:
        raise UnsupportedPlatform(
            f"{platform_key!r} payloads cannot be built here: a minimal payload "
            f"for this platform would omit a field an invariant depends on "
            f"({BUILDER_REQUIRED_PLATFORMS[platform_key]}). Use "
            f"`post_info_for(conn, ...)`, which reads the capability probes and "
            f"dispatches to connectors.payload_builders -- the module that "
            f"refuses to build a non-compliant payload at all."
        )
    if platform_key != "instagram":
        raise UnsupportedPlatform(
            f"no AI-disclosure field is known for platform {platform!r}; "
            f"REQ-002 forbids building a payload that cannot disclose. "
            f"Known platforms: {sorted(DISCLOSURE_FIELDS)}"
        )
    return build_instagram_post_info(caption=caption)


def _media_type_for_kind(kind: str) -> str | None:
    """`content_items.kind` in the probe table's vocabulary, or None if unmapped."""
    return MEDIA_TYPE_FOR_KIND.get(str(kind).strip().lower())


def _placement_kwargs(platform: str, content_format: str | None) -> dict[str, Any]:
    """
    The payload keys a format's PLACEMENT requires, or nothing at all.

    Instagram takes `contentType: "story"` for Stories and omits it for feed
    posts and reels (`connectors/payload_builders.py`), so the whole mapping is
    "story placements get a contentType, everything else gets nothing".

    An unknown format returns `{}` and the payload is byte-identical to what it
    was before placements existed. That matters more than it looks: every post
    this system has published so far went out with no `contentType`, and a
    change here that started sending one for a feed post would be a silent
    change to live behaviour on the one path that touches a real account.

    NOT OBSERVED YET. `contentType` is documented and has never been exercised
    on a live post through this bridge. The first Story published through it is
    the measurement, and until then this is a documented shape rather than a
    proven one -- the same standing the Facebook disclosure field had before
    D-49 settled it, and it should be watched the same way.
    """
    spec = formats_for(platform).get(str(content_format or "").strip().lower())
    if not spec:
        return {}
    if spec.get("placement") == "story":
        return {"content_type": "story"}
    return {}


def post_info_for(
    conn: Any,
    *,
    platform: str,
    caption: str,
    kind: str,
    media_items: Sequence[dict] | None = None,
    privacy_level: str = SELF_ONLY,
    content_uuid: str | None = None,
    content_format: str | None = None,
    first_comment: str | None = None,
    media_paths: Sequence[str] | None = None,
    audio_configuration: dict | None = None,
) -> dict:
    """
    THE production payload construction site. Dispatch only -- it builds nothing.

    Every probe argument below is read from `capability_probes` on THIS call,
    through `publish.guard.capability_probe_passed`, and handed to the builder as
    a boolean. That is the whole reason the builders take booleans instead of a
    connection (see `connectors/payload_builders.py`'s own note): one read, one
    answer, so the builder's refusal and the guard's refusal are derived from the
    same row rather than from two independent lookups that can drift.

    Raises `PlatformError` (the builders' typed refusal) when an invariant says
    this payload may not exist -- notably REQ-029 for a Facebook link post, which
    is enforced HERE and nowhere else on the publish path. `run_submit` catches
    it per channel and refuses that channel before approval, intent, upload or
    any adapter call.

    `privacy_level` is passed in rather than defaulted by the builder, and the
    default lives on `run_submit`'s signature. REQ-032's cap is a decision, and
    the builder deliberately refuses to make it on a caller's behalf; this
    module is the caller, so this module makes it -- visibly, in one place.

    `first_comment` (D-71) carries the per-post tracked link into `firstComment`
    for Instagram and Facebook. On FACEBOOK, and only there, the caption's own
    link line is simultaneously replaced with a pointer at the comments -- the
    operator's growth guide directs no outbound links in FB caption text, a
    distribution claim that stays `[M]` (tactic under test) and never becomes a
    rule this function asserts. The REQ-002 disclosure sentence is untouched by
    the substitution: it is a different line, and the guard downstream checks
    the caption that actually goes out.

    `media_paths` (2026-10-06) is a carousel's ordered slide list, from
    `content_variants.media_paths`. Only its LENGTH is read here: each slide's
    URL is `public_url_for(slide_key(content_uuid, i))`, derived without an
    upload for WINDOWS #12's reason, so the payload names every slide before
    the operator is asked and `publish/orchestrator.py` later asserts its
    uploads returned exactly these URLs in exactly this order. Instagram only;
    any other platform handed slides is refused as a payload, though
    `_variant_channel_plan`'s format check normally refuses it first.
    """
    platform_key = str(platform).strip().lower()

    if media_paths is not None:
        if platform_key != "instagram":
            raise PlatformError(
                f"a multi-image (carousel) payload cannot be built for "
                f"{platform_key!r}: the carousel contract is Instagram only, "
                f"and no other platform's multi-photo shape has been "
                f"transcribed."
            )
        if media_items is not None:
            raise ValueError(
                "pass media_paths OR media_items, not both: two answers to "
                "'which media is this post' is how a payload and its upload "
                "come to disagree"
            )
        if not content_uuid:
            raise PlatformError(
                "a carousel payload needs the content uuid: every slide's URL "
                "is derived from it (publish.upload.slide_key)"
            )
        media_items = [
            {"type": "image", "url": public_url_for(slide_key(content_uuid, index))}
            for index in range(len(media_paths))
        ]

    if platform_key == "instagram":
        # No probe gate, and the asymmetry is evidence-shaped rather than an
        # oversight: `isAiGenerated` is documented to cover feed posts, Reels,
        # Stories AND carousels [CITED], so there is no unobserved media type to
        # gate on. `publish/guard.py` omits Instagram from its probe list for the
        # same reason and cites the same line.
        # PLACEMENT, from the platform catalogue rather than from the caller's
        # opinion. `agents/hypotheses.py::PLATFORM_FORMATS` is what says a
        # `story_image` is a Story and a `reel` is not, and `contentType` is
        # omitted for feed and reels and sent only for Stories -- so a format
        # the catalogue does not know contributes nothing and the payload is
        # exactly what it was before this existed.
        #
        # Derived here rather than passed as a boolean by every call site: the
        # publish path already learned once, on 2026-08-31, what happens when
        # something about WHICH channel a post is for is decided by the caller
        # instead of looked up.
        # THE MEDIA TYPE TRAVELS, OR THE BRIDGE VALIDATES A VIDEO AS A PHOTO.
        # Commit 900cace taught `zernio_client._publish_body` to POP `mediaType`
        # off `post_info` and put it on the single-asset media item -- and fixed
        # only that half. This branch never SENT one, so the pop always found
        # nothing, the item defaulted to "image", and every approved Instagram
        # reel was refused by the bridge with "Failed to validate Instagram
        # image: unrecognized file format" -- on the far side of the operator's
        # yes, which is the worst place for it. The kind cannot be sniffed from
        # the URL (D-35 makes the object key a bare uuid with no extension), so
        # it has to be carried from `content_items.kind` through here. Sent only
        # on the single-asset path: an explicit `media_items` list already
        # carries a type per item, and a second signal beside it would be two
        # answers to one question.
        return build_instagram_post_info(
            media_items=media_items,
            caption=caption,
            first_comment=first_comment,
            # A trending catalogue track on Reels only (2026-10-08); the caller
            # resolves it and passes None for everything else.
            **({"audioConfiguration": audio_configuration} if audio_configuration else {}),
            **(
                {}
                if media_items is not None
                else {"mediaType": _media_type_for_kind(kind) or "image"}
            ),
            **_placement_kwargs(platform_key, content_format),
        )

    if platform_key == "tiktok":
        return build_tiktok_post_info(
            privacy_level=privacy_level,
            media_type=_media_type_for_kind(kind),
            public_visibility_verified=capability_probe_passed(
                conn, "tiktok", CAPABILITY_PUBLIC_VISIBILITY
            ),
            disclosure_confirmed_for_photo=capability_probe_passed(
                conn, "tiktok", CAPABILITY_AI_DISCLOSURE, "photo"
            ),
            caption=caption,
        )

    if platform_key == "facebook":
        # WINDOWS #12, closed. Facebook's builder needs mediaItems as
        # {type, url} at BUILD time -- REQ-029 is enforced by knowing there is
        # real media and what kind -- but the upload runs after the guard, so
        # no URL exists yet. `public_url_for` resolves that without reordering
        # anything: the object key IS the content UUID (D-35), the UUID exists
        # before this call, and the URL is a local construction over (project
        # URL, bucket, key). Same value the later upload returns, derived from
        # the same `_object_key`.
        #
        # Derived HERE and not in `run_submit`, so it reaches ONLY Facebook.
        # Instagram's builder appends `mediaItems` to its payload whenever it is
        # given any, and its payload is currently built without them; adding
        # them would change what goes on the wire for the one channel about to
        # make a real post. A fix for Facebook must not edit Instagram's
        # payload as a side effect.
        items = media_items
        if items is None and content_uuid:
            items = [
                {
                    "type": _media_type_for_kind(kind) or "photo",
                    "url": public_url_for(content_uuid),
                }
            ]
        # D-71: with the link moving to the first comment, the CAPTION's link
        # line becomes a pointer at the comments -- on Facebook only, and only
        # when a first comment is actually being sent, so a caption is never
        # left pointing at a comment that will not exist by policy. (It can
        # still point at one the bridge then refuses to place -- `firstComment`
        # is unverified live -- which is why the fail-soft path in the
        # orchestrator records `publish.first_comment_not_placed` for the
        # operator to act on.) The substitution targets the exact "Play Now:
        # <url>" line `generation/copy.assemble_caption` writes; a caption
        # without that line passes through byte-identical.
        fb_caption = (
            _caption_with_link_in_comments(caption, first_comment)
            if first_comment
            else caption
        )
        return build_facebook_post_info(
            media_items=items,
            disclosure_confirmed=_facebook_disclosure_confirmed(fb_caption),
            caption=fb_caption,
            first_comment=first_comment,
        )

    raise UnsupportedPlatform(
        f"no AI-disclosure field is known for platform {platform!r}; "
        f"REQ-002 forbids building a payload that cannot disclose. "
        f"Known platforms: {sorted(DISCLOSURE_FIELDS)}"
    )


def _facebook_disclosure_confirmed(caption: str) -> bool:
    """
    Does the caption about to go out carry the AI disclosure? (D-49)

    This function used to read `capability_probes` and ask whether
    `provenance_info` had been OBSERVED forwarded by Zernio. D-49 retired that
    question by answering it: WINDOWS #17 / Open Question 2 resolved NEGATIVE --
    Zernio exposes no structured AI-disclosure field for Facebook at all -- so
    on this platform the CAPTION is the REQ-002 mechanism, and there is no flag
    elsewhere that could be covering for it.

    THE BUG THIS FIXES, because it stranded the largest channel silently.
    `publish/guard.py` and `connectors/payload_builders.py` were both moved to
    the caption route by D-49; this call site was not, and nothing failed
    loudly. It kept computing `disclosure_confirmed` from a probe row for a
    mechanism D-49 had just established can never be observed -- so no probe
    could legitimately ever exist, `build_facebook_post_info` was handed False
    on every call, and every Facebook publish was refused before approval. The
    decision's own summary reads "D-49 -- Facebook publishes again. This
    unblocked the LARGEST channel: 35K followers against Instagram's 1,885",
    and the effect of leaving this function behind was the exact opposite of
    that, for nine days, reported as a correct fail-closed default.

    `publish/guard.py`'s `test_facebook_no_longer_needs_a_probe_row` exists to
    stop somebody "restoring" the probe gate they remember. It guards the guard;
    nobody wrote the equivalent for this construction site, which is why the
    stale half survived. There is one now.

    WHAT THIS IS NOT. It is not a weakening of REQ-002 and not the caller
    asserting something it has not checked. `build_facebook_post_info` checks the
    caption for the same marker INDEPENDENTLY and refuses first with the more
    actionable message; `publish/guard.py` checks it again against the payload
    actually about to go out; and `generation/compliance.py` fails a
    Facebook-destined caption that lacks it before it ever reaches publish. Three
    independent readings of the real bytes, each on every publish. That is
    STRICTER than the probe it replaces, which was recorded once and trusted
    forever.

    The marker is read from `publish.guard` rather than restated, so this
    module has no fourth copy of the phrase to drift.
    """
    return AI_DISCLOSURE_CAPTION_MARKER in str(caption or "").casefold()


#: What a Facebook caption says where its link used to be (D-71). The operator's
#: guide has the caption POINT at the comments rather than carry the URL; the
#: "Play Now" phrasing survives so the call-to-action the operator chose (D-70)
#: reads the same either way.
LINK_IN_COMMENTS_POINTER = "Play Now: link in the comments"


def _caption_with_link_in_comments(caption: str, first_comment: str) -> str:
    """
    Replace the caption's tracked-link line with the comments pointer. D-71.

    `first_comment` IS the link line: both are built as
    `f"{ATTRIBUTION_CALL_TO_ACTION} {url}"` (the comment by
    `generation.attribution.first_comment_for_post`, the caption line by
    `generation.copy.assemble_caption`), so an exact substring replace of one
    with the pointer is the whole transform. The fallback replaces a BARE
    occurrence of the same URL -- a hand-edited caption that kept the link but
    reworded the lead-in -- and a caption containing neither passes through
    byte-identical, because there is nothing to move.

    The REQ-002 disclosure sentence is a different line and is never touched;
    `build_facebook_post_info` re-checks the transformed caption for the
    marker, so this cannot silently eat the disclosure.
    """
    text = str(caption or "")
    line = str(first_comment).strip()
    if line and line in text:
        return text.replace(line, LINK_IN_COMMENTS_POINTER)
    url = line.rsplit(" ", 1)[-1] if line else ""
    if url and url in text:
        return text.replace(url, "link in the comments")
    return text


def _campaign_text_for(
    conn: Any, item: dict[str, Any], platform: str
) -> tuple[str, str | None] | None:
    """
    `(caption, first_comment)` with this channel's campaign link, or None.

    None means the asset uses no campaign links (`attribution.campaign_links`)
    and the stored per-post link path below applies, unchanged. Blitzmate's
    operator instructions (2026-10-21) need a DIFFERENT link per platform --
    another base and `pscn` -- so the link is built here, per channel, from the
    post's id, go-live date and template family: deterministic, so the same
    post always gets the same link and `ops.blitzmate_link_ledger` can list it.
    A link the builder refuses RAISES, and the caller refuses the channel: an
    invalid link is never posted.
    """
    if not item.get("content_item_id"):
        return None
    row = conn.execute(
        "SELECT slug FROM assets WHERE id = %s", (item["asset_id"],)
    ).fetchone()
    if row is None:
        return None
    from generation.attribution import campaign_post_text

    live_at = item.get("planned_for") or dt.datetime.now(dt.timezone.utc)
    return campaign_post_text(
        str(row[0]),
        caption=item["caption"],
        platform=platform,
        content_format=item.get("format"),
        item_id=int(item["content_item_id"]),
        live_at=live_at.astimezone(dt.timezone.utc) if live_at.tzinfo else live_at,
        template_id=item.get("template_id"),
        topic_cluster=item.get("topic_cluster"),
    )


def _first_comment_for(
    conn: Any, *, asset_id: int, attribution_url: str | None, platform: str
) -> str | None:
    """
    The first-comment text for one channel, or None -- and None NEVER blocks.

    The tracked link is read from the VARIANT ROW (`content_variants.
    attribution_url`, stored as published, D-51), not rebuilt: rebuilding at
    publish time could disagree with what the caption already carries and what
    Stage 6 will read back. No stored link -- a hand-written post, an item
    generated before D-51 -- means no comment, which is the pre-D-71 behaviour
    for exactly those posts.

    Failures resolve to None WITH an event rather than raising: a
    misconfigured attribution block must not make an approved post
    unpublishable over a comment. That is the same soft edge the bridge-side
    `firstComment` rejection gets, for the same reason.
    """
    if not attribution_url:
        return None
    try:
        row = conn.execute(
            "SELECT slug FROM assets WHERE id = %s", (asset_id,)
        ).fetchone()
        if row is None:
            return None
        from generation.attribution import first_comment_for_post

        return first_comment_for_post(
            str(row[0]), attribution_url, platform=platform
        )
    except Exception as exc:  # noqa: BLE001 -- a comment is never worth the post
        log_event(
            conn,
            "publish.first_comment_unavailable",
            asset_id=asset_id,
            platform=platform,
            error=f"{type(exc).__name__}: {exc}",
        )
        return None


def _caption_with_comment_pointer(
    conn: Any, asset_id: int, caption: str, first_comment: str
) -> str:
    """The caption plus the asset's "link is in the first comment" line. Never raises."""
    try:
        row = conn.execute("SELECT slug FROM assets WHERE id = %s", (asset_id,)).fetchone()
        if row is None:
            return caption
        from generation.attribution import caption_with_comment_pointer

        return caption_with_comment_pointer(str(row[0]), caption, first_comment)
    except Exception:  # noqa: BLE001 -- a pointer line is never worth the post
        return caption


def _audio_name_for(conn: Any, asset_id: Any) -> str | None:
    """The asset's configured Reel sound name, or None. Never raises."""
    try:
        row = conn.execute("SELECT slug FROM assets WHERE id = %s", (asset_id,)).fetchone()
        if row is None:
            return None
        from generation.soundtrack import instagram_audio_name

        return instagram_audio_name(str(row[0]))
    except Exception:  # noqa: BLE001 -- a sound name is never worth the post
        return None


#: Trending audio for one Instagram account, cached for an hour so a burst of
#: Reels costs one catalogue call: {account_id: (fetched_at, tracks)}.
_AUDIO_CACHE: dict[str, tuple[float, list[dict]]] = {}


def _trending_audio_for(
    conn: Any, *, adapter: Any, platform: str, content_format: str | None, seed: str | None
) -> dict | None:
    """
    `audioConfiguration` for an Instagram Reel -- a TRENDING catalogue track --
    or None, and None never blocks. Operator 2026-10-08: "i think instagram
    even enables you to add trendy soundtracks". [CITED] Zernio: catalogue
    audio is Reels-only and needs a Facebook-Login account.

    `videoVolume: 0` mutes the file's own sound: the file already carries a
    baked soundtrack (`generation.soundtrack`, for every other channel), and two
    songs at once is worse than either. The track is chosen from the current
    trending list by a hash of the post, so a retry picks the same one.
    """
    import hashlib
    import time

    if str(platform).lower() != "instagram" or str(content_format or "").lower() != "reel":
        return None
    search = getattr(adapter, "instagram_audio", None)
    account_id = str(getattr(adapter, "account_id", "") or "")
    if search is None or not account_id or not seed:
        return None
    try:
        cached = _AUDIO_CACHE.get(account_id)
        if cached and time.time() - cached[0] < 3600:
            tracks = cached[1]
        else:
            tracks = search()
            _AUDIO_CACHE[account_id] = (time.time(), tracks)
        music = [t for t in tracks if str(t.get("audioType") or "music").lower() == "music"][:15]
        if not music:
            return None
        pick = music[int(hashlib.sha256(f"ig-audio:{seed}".encode()).hexdigest(), 16) % len(music)]
        log_event(conn, "publish.trending_audio", platform="instagram", account_id=account_id,
                  audio_id=str(pick["audioId"]), title=pick.get("title"), artist=pick.get("displayArtist"),
                  content_uuid=seed)
        return {"audioId": str(pick["audioId"]), "audioVolume": 100, "videoVolume": 0}
    except Exception as exc:  # noqa: BLE001 -- trending audio is never worth the post
        log_event(conn, "publish.trending_audio_unavailable", platform="instagram",
                  account_id=account_id, error=f"{type(exc).__name__}: {exc}"[:400])
        return None


def _resolve_asset(conn: Any, slug: str) -> int:
    row = conn.execute("SELECT id FROM assets WHERE slug = %s", (slug,)).fetchone()
    if row is None:
        raise LookupError(f"no asset with slug {slug!r}")
    return row[0]


def _resolve_channels(
    conn: Any, asset_id: int, handles: Sequence[str]
) -> list[tuple[int, str, str | None]]:
    """
    (channel_id, platform, credential_ref) for each requested handle, in order.

    `credential_ref` carries the bridge account id under the Zernio model:
    there is ONE shared API key covering every connected account, and each
    account is identified by a Zernio-assigned `accountId` which is not a secret
    at all (RESEARCH Pattern 3). The column's contract is "a REFERENCE to a
    credential, never the credential", and an account id honours it.

    One query rather than one per handle -- Supabase is across the network, and
    per-row chatter is the cost model this project was told to design around.
    """
    # A request may be bare (`@name`) or platform-qualified (`instagram:@name`).
    # Qualification exists because a handle alone is not always unique on an
    # asset -- see AmbiguousChannel below. Parsed on the FIRST colon only:
    # handles themselves may contain colons, platforms may not.
    wanted: list[tuple[str | None, str]] = []
    for requested in handles:
        text = str(requested).strip()
        platform_hint: str | None = None
        if ":" in text and not text.startswith("@"):
            head, _, tail = text.partition(":")
            if head.strip().lower() in PLATFORM_HINTS:
                platform_hint, text = head.strip().lower(), tail.strip()
        wanted.append((platform_hint, text))

    rows = conn.execute(
        "SELECT DISTINCT ON (c.id) c.id, c.platform, c.handle, acc.credential_ref "
        "FROM channels c "
        "LEFT JOIN accounts acc ON acc.channel_id = c.id AND acc.status = 'active' "
        "WHERE c.asset_id = %s AND c.handle = ANY(%s) "
        "ORDER BY c.id, acc.id",
        (asset_id, [h for _p, h in wanted]),
    ).fetchall()

    # AMBIGUITY IS REFUSED, NOT RESOLVED. This used to be a dict comprehension
    # keyed on the handle, which meant two channels sharing one handle on the
    # same asset silently collapsed to whichever row came last -- and on
    # 2026-08-31 that sent a post intended for Instagram to the FACEBOOK channel.
    # It was caught only because Facebook happened to be refused-closed by
    # REQ-002; with the disclosure probe recorded it would have published to the
    # wrong platform and reported success.
    #
    # Same shape as CR-02: when two candidates exist and nothing in the call says
    # which, there is no safe ranking, only a refusal. Handles are not unique per
    # asset in the schema (`channels` has no such constraint) and making them
    # unique would be wrong -- one brand legitimately uses the same @name on
    # several platforms. So the ambiguity is real and belongs to the CALLER to
    # resolve, by platform-qualifying the handle.
    by_handle: dict[str, list[tuple[int, str, str | None]]] = {}
    for channel_id, platform, handle, credential_ref in rows:
        by_handle.setdefault(handle, []).append((channel_id, platform, credential_ref))

    missing = [h for _p, h in wanted if h not in by_handle]
    if missing:
        raise UnknownChannel(
            f"asset {asset_id} has no channel(s) with handle(s) {missing!r}"
        )

    resolved: list[tuple[int, str, str | None]] = []
    for platform_hint, handle in wanted:
        candidates = by_handle[handle]
        if platform_hint is not None:
            candidates = [c for c in candidates if c[1] == platform_hint]
            if not candidates:
                raise UnknownChannel(
                    f"asset {asset_id} has no {platform_hint!r} channel with "
                    f"handle {handle!r}"
                )
        if len(candidates) > 1:
            detail = ", ".join(
                f"{platform}:{handle} (channel {cid})" for cid, platform, _ in candidates
            )
            raise AmbiguousChannel(
                f"handle {handle!r} matches {len(candidates)} channels on asset "
                f"{asset_id}: {detail}. Refusing rather than picking one -- a "
                f"post routed to the wrong platform is worse than a post that "
                f"does not go out. Qualify it as 'platform:handle', e.g. "
                f"'{candidates[0][1]}:{handle}'."
            )
        resolved.append(candidates[0])
    return resolved


class AttributesIncomplete(ValueError):
    """
    REQ-021: a hand-written post reached `run_submit` without its attributes.

    Raised here rather than left to `publish.guard.AttributesNotSet` at the
    publish seam, and the difference matters to the operator: this fires BEFORE
    the `content_items` row is written, so a submit with missing attributes
    leaves nothing behind to clean up. The guard is the backstop that makes the
    rule structural; this is the error message that tells the person at the
    terminal which six values they still owe.
    """


def _require_attributes(attributes: Any) -> dict[str, Any]:
    """
    The six required categorical columns, all present, all non-empty strings.

    Plus the optional `story_type`, which must be a known type (or a non-level)
    when given. See `_REQUIRED_ATTRIBUTE_COLUMNS`.

    The column list is IMPORTED from `strategy.correlation`, which owns it,
    rather than restated: REQ-021's decorrelation audit reads exactly these six
    and refuses a NULL in any of them, so a hand-written post tagged with five
    of them would be a post the audit can never include. Two lists that agree
    today is the drift this codebase keeps naming.

    `uses_trend_audio` and `template_id` are deliberately NOT required.
    `uses_trend_audio` is a boolean the schema defaults to false and REQ-026
    keeps false (audio is generated or silent, never platform-native), and
    `template_id` is an identifier rather than a category -- neither is part of
    the attribute-level read the requirement exists to make valid.
    """
    if not isinstance(attributes, Mapping):
        raise AttributesIncomplete(
            f"attributes must be a mapping of the categorical "
            f"content_attributes columns {list(_REQUIRED_ATTRIBUTE_COLUMNS)}; got "
            f"{type(attributes).__name__}"
        )
    missing = [
        column
        for column in _REQUIRED_ATTRIBUTE_COLUMNS
        if not isinstance(attributes.get(column), str)
        or not attributes[column].strip()
    ]
    if missing:
        raise AttributesIncomplete(
            f"REQ-021 requires every post to carry a content_attributes row "
            f"written BEFORE publish, and this submit is missing "
            f"{missing}. They are required rather than defaulted because an "
            f"attribute this code chose is not an attribute anybody decided -- "
            f"and in the table it is indistinguishable from one that was. "
            f"Supply them with --attr NAME=VALUE, one per column: "
            f"{list(_REQUIRED_ATTRIBUTE_COLUMNS)}."
        )
    unknown = sorted(set(attributes) - set(CATEGORICAL_COLUMNS) - {"template_id"})
    if unknown:
        raise AttributesIncomplete(
            f"unknown content_attributes column(s) {unknown}; a misspelled "
            f"column would be silently dropped and the post would publish "
            f"tagged with less than the operator thought. Known: "
            f"{list(CATEGORICAL_COLUMNS)} plus optional 'template_id'."
        )
    resolved = {
        column: attributes[column].strip() for column in _REQUIRED_ATTRIBUTE_COLUMNS
    }
    if "story_type" in attributes:
        story = attributes["story_type"]
        story = story.strip() if isinstance(story, str) else story
        if story not in STORY_TYPES and story not in NON_LEVELS:
            raise AttributesIncomplete(
                f"story_type {story!r} is not a known story type; known: "
                f"{list(STORY_TYPES)} (or 'none' for a still)."
            )
        resolved["story_type"] = story
    if "template_id" in attributes:
        resolved["template_id"] = attributes["template_id"]
    return resolved


def _insert_hand_written_attributes(
    conn: Any, content_item_id: int, attributes: Mapping[str, Any], *, kind: str
) -> None:
    """
    The operator's own attribute row, written in the item's transaction.

    A near-twin of `strategy.allocator._insert_content_attributes` and NOT a
    call to it, deliberately. That function is half of the calendar's
    fractional-factorial design: the values it writes come from a design that
    balances them across a 13-week cycle, and importing it here would make an
    ad-hoc operator post look, to any later reader of the call graph, like part
    of that design. It is not -- a hand-written post is a one-off whose
    attributes the operator chose, and REQ-021's decorrelation guarantee is a
    claim about the CALENDAR, never about this row. Two INSERTs, two provenances,
    said out loud.

    `uses_trend_audio` is left to the schema's `NOT NULL DEFAULT false` rather
    than written: REQ-026 keeps it false on every path (audio is generated or
    silent), and a column this function set explicitly would be a column a
    future caller could set the other way.
    """
    conn.execute(
        "INSERT INTO content_attributes "
        "(content_item_id, hook_type, format, topic_cluster, cta_type, "
        " length_bucket, time_block, story_type, template_id) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)",
        (
            content_item_id,
            attributes["hook_type"],
            attributes["format"],
            attributes["topic_cluster"],
            attributes["cta_type"],
            attributes["length_bucket"],
            attributes["time_block"],
            attributes.get("story_type") or default_for_kind(kind),
            attributes.get("template_id"),
        ),
    )


def approval_preview(
    content_item_id: int, caption: str, targets: Sequence[ChannelTarget]
) -> str:
    """
    What the operator reads under the image before deciding.

    The caption VERBATIM, because the caption is the thing being approved. Not
    truncated, not summarised, not reformatted -- an operator authorising a post
    to a live brand account is entitled to the exact words that will appear on
    it, and a preview that paraphrases is worse than none because it still looks
    authoritative.

    WHY THIS EXISTS. Both submit paths called `approve_and_begin` without
    `text=`, so every approval ever sent was the default line: "Publish content
    item 15 to 1 channel(s)?" with Approve and Reject under it. The operator,
    2026-09-10, having just approved the first fully generated post: "I want to
    see the post itself (text and image) on the telegram request, otherwise what
    am I even approving?" REQ-001 makes that human decision the transaction
    boundary for publishing and D-39 rejected auto-approval so the approval row
    would encode a real decision -- an approval given without sight of the
    content is the same empty row reached by a different route.

    The channel list goes ABOVE the caption: the first Facebook publish went to
    a 35K-follower page and the first Instagram one to 1,885, and which account
    it is changes how carefully the rest gets read.

    PLATFORM AND CHANNEL ID, not the handle, and `ChannelTarget` not carrying a
    handle is the reason it reads better that way. This asset uses
    @ginrummysuper on both platforms, and on 2026-08-31 that ambiguity sent a
    post intended for Instagram to Facebook -- so a preview naming only the
    handle would be least informative in exactly the case that has already gone
    wrong. `(platform, channel_id)` is what `_resolve_channels` disambiguates TO.
    """
    where = (
        ", ".join(f"{t.platform} (channel {t.channel_id})" for t in targets)
        or "no channel"
    )
    return (
        f"Publish item {content_item_id} to {where}?\n\n"
        f"--- caption as it will be posted ---\n"
        f"{caption}"
    )


def run_submit(
    conn: Any,
    *,
    asset_slug: str,
    file_path: str,
    kind: str,
    caption: str,
    channel_handles: Sequence[str],
    attributes: Mapping[str, Any],
    notifier: Any,
    adapter_for: Callable[[ChannelTarget, str | None], Any] | None = None,
    upload: Callable[[str, str | None], str] | None = None,
    media_items: Sequence[dict] | None = None,
    privacy_level: str = SELF_ONLY,
    crash_at: str | None = None,
    max_polls: int = 10,
) -> SubmitResult:
    """
    Write the item, ask the operator, publish. The whole path, in one call.

    Everything external is a parameter WITH A PRODUCTION DEFAULT: the notifier,
    the per-channel adapter factory and the upload step. That is what lets the
    crash-injection tests drive this exact function with fakes while `main()`
    drives it with the real things -- same code, different edges, and no
    test-only branch anywhere in between.

    `adapter_for=None` engages `production_adapters` -- one `ZernioPublisher`
    per (account, platform), constructed from `accounts.credential_ref`
    (RESEARCH Pattern 2/3). `upload=None` engages `publish.upload.upload_asset`.
    Passing either explicitly is the injectable seam 02-01 established.

    `privacy_level` defaults to `SELF_ONLY` HERE rather than inside the builder.
    REQ-032's cap is a decision and `build_tiktok_post_info` refuses to make it
    for a caller who forgot; this function is that caller, so the decision is
    written once, visibly, on a signature.

    Ordering, and why it is not an implementation detail:

        build post_info  ->  build adapters  ->  ASK THE OPERATOR  ->  publish

    Both refusals that can be known up front -- a payload an invariant forbids
    (REQ-029's Facebook link post) and a channel with no usable Zernio account --
    are settled BEFORE `approve_and_begin`. So a refused channel leaves no
    approval, no intent marker, no upload and no adapter call, and the operator
    is never paged to authorise a post that was never going to happen. A
    sibling channel is unaffected either way (D-40: channels are independent
    acts, never one distributed transaction).
    """
    if kind not in CONTENT_KINDS:
        raise ValueError(f"unknown kind {kind!r}; expected one of {CONTENT_KINDS}")
    if not channel_handles:
        raise ValueError("at least one channel handle is required")

    # BEFORE the INSERT, so an incomplete submit leaves no orphan item behind.
    resolved_attributes = _require_attributes(attributes)

    asset_id = _resolve_asset(conn, asset_slug)

    # ONE transaction for the item and its attributes, copied from
    # `strategy.allocator.build_week_calendar` for its reason: REQ-021's
    # guarantee is that the attributes existed before the post did, and a
    # process that dies between the two INSERTs must leave NEITHER. An item
    # without attributes is not merely untagged -- it is an item the publish
    # guard will refuse forever, sitting in `content_items` looking publishable.
    #
    # `content_variants` joins the same transaction for the D-40 reason applied
    # one level down: three rows describing one post should not be able to exist
    # in two-thirds.
    with conn.transaction():
        # `uuid` defaults server-side via gen_random_uuid(), so the stable
        # external identifier REQ-001 builds on exists from the instant the row
        # does -- it is never supplied by the caller and never generated in
        # Python.
        content_item_id, content_uuid = conn.execute(
            "INSERT INTO content_items (asset_id, kind, status) "
            "VALUES (%s, %s, %s) RETURNING id, uuid::text",
            (asset_id, kind, "draft"),
        ).fetchone()

        _insert_hand_written_attributes(
            conn, content_item_id, resolved_attributes, kind=kind
        )

        # The hand-written post's bytes and copy land where a generated one
        # will: `content_variants` is the schema's home for asset_path +
        # caption_text, and Phase 3 selects a variant here instead of a human
        # writing one.
        conn.execute(
            "INSERT INTO content_variants "
            "(content_item_id, label, asset_path, caption_text, is_selected) "
            "VALUES (%s, %s, %s, %s, true)",
            (content_item_id, "hand-written", file_path, caption),
        )

    resolved = _resolve_channels(conn, asset_id, channel_handles)

    # -- refusal pass 1: the payload ----------------------------------------
    # `post_info_for` is the ONLY construction site. A `PlatformError` here is a
    # builder saying an invariant forbids this payload -- REQ-029 for a Facebook
    # link post, REQ-032 for an unprobed TikTok visibility, REQ-002 for an
    # unprobed disclosure mechanism. There is deliberately no fallback branch
    # assembling a dict by hand: that fallback IS the bypass this plan closed.
    targets: list[ChannelTarget] = []
    refusals: dict[int, ChannelResult] = {}
    for channel_id, platform, _credential_ref in resolved:
        try:
            post_info = post_info_for(
                conn,
                platform=platform,
                caption=caption,
                kind=kind,
                media_items=media_items,
                privacy_level=privacy_level,
                content_uuid=content_uuid,
            )
        except PlatformError as exc:
            refusals[channel_id] = _refuse_channel(
                conn,
                content_item_id=content_item_id,
                channel_id=channel_id,
                platform=platform,
                reason="payload_refused",
                error=str(exc),
            )
            continue
        targets.append(
            ChannelTarget(
                channel_id=channel_id, platform=platform, post_info=post_info
            )
        )

    # -- refusal pass 2: the adapter ----------------------------------------
    # Before approval, so a channel with no usable Zernio accountId leaves no
    # intent marker to reconcile later.
    adapters = _adapters_for(conn, targets, resolved, adapter_for)
    publishable: list[ChannelTarget] = []
    for target in targets:
        adapter = adapters.get(target.channel_id)
        if isinstance(adapter, UnconfiguredAccount):
            refusals[target.channel_id] = _refuse_channel(
                conn,
                content_item_id=content_item_id,
                channel_id=target.channel_id,
                platform=target.platform,
                reason="account_not_configured",
                error=adapter.reason,
            )
            continue
        publishable.append(target)

    if not publishable:
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            ("refused", content_item_id),
        )
        return SubmitResult(
            content_item_id=content_item_id,
            content_uuid=content_uuid,
            approval=None,
            results=_in_request_order(resolved, refusals, []),
        )

    # D-39: the operator's reply is what opens the transaction that writes the
    # approval decision and every per-channel intent marker together.
    approval = approve_and_begin(
        conn,
        content_item_id,
        publishable,
        notifier,
        # The hand-written path already holds both: `file_path` is the file
        # `upload_asset` is about to send, so the preview shows the artifact
        # rather than a render of it.
        text=approval_preview(content_item_id, caption, publishable),
        media_path=file_path,
        max_polls=max_polls,
    )

    conn.execute(
        "UPDATE content_items SET status = %s WHERE id = %s",
        ("approved", content_item_id),
    )

    results = publish_item(
        conn,
        content_item_id,
        publishable,
        adapters,
        upload if upload is not None else upload_asset,
        crash_at=crash_at,
        # The attempt ids `approve_and_begin` just committed. Without them the
        # orchestrator cannot tell its OWN marker from crash residue -- see
        # `publish/orchestrator.publish_item` for what that costs.
        attempts=approval.attempts,
    )
    return SubmitResult(
        content_item_id=content_item_id,
        content_uuid=content_uuid,
        approval=approval,
        results=_in_request_order(resolved, refusals, results),
    )


def _safety_gate_refused(verdicts: Mapping[str, Any]) -> bool:
    """
    Did the SAFETY gate itself run and refuse? REQ-028's trigger, read narrowly.

    REQ-028 names one of the five REQ-018 gates by name -- "any safety-gate
    failure ... demotes it back" -- so this reads `qa_json['safety']` and
    nothing else. A spec, phash, vision_qa or aesthetic failure still refuses
    the publish (`_publishable_variant` is unchanged); it just does not cost the
    channel its autonomy.

    THE SUBTLE CASE, AND WHY `skipped` IS EXCLUDED. `qa_gates.run_gates` records
    the gates it never reached as `{"passed": False, "skipped": True, "reason":
    "not run: gate 'aesthetic' already failed"}` -- so `passed is False` cannot
    on its own distinguish "safety refused this image" from "safety never ran
    because an earlier gate stopped the chain". Counting the skipped form would
    make EVERY gate failure a safety failure and erase the distinction REQ-028
    draws, which is the only reason it names one gate rather than five.

    The direction of that choice is defensible because nothing publishes either
    way: `VariantGateFailed` is raised regardless, so excluding the skipped form
    costs a demotion, never a post. If the safety gate is to cost a channel its
    autonomy, it should be because the safety gate looked and said no.

    A missing `safety` key is not a failure here either -- that is
    `VariantNotGated`'s case (the gate never ran at all), which raises a
    different exception and never reaches this function.
    """
    verdict = verdicts.get("safety")
    if not isinstance(verdict, Mapping):
        return False
    return verdict.get("passed") is not True and not verdict.get("skipped")


def _demote_on_safety_gate_failure(
    conn: Any, content_item_id: int, channel_handles: Sequence[str]
) -> None:
    """
    REQ-028's demotion, fired on the refusal path and changing nothing about it.

    An ADDED SIDE EFFECT, never a replacement for the refusal. The caller
    catches `VariantGateFailed`, calls this, and re-raises the identical
    exception -- so every existing contract about what `submit_variant` does
    with an unpublishable variant is untouched, and a reader checking whether
    the refusal still happens does not have to reason about this function at
    all.

    EVERY targeted channel, not one. The gate judged the ITEM, and the item was
    aimed at all of these; demoting only the first would leave the others
    unattended on the strength of a post that just failed safety.

    Swallows its own failures. This runs inside an `except` block on a path that
    is already refusing to publish, so an error here must not replace
    `VariantGateFailed` -- an operator debugging a refused post would get a
    traceback about channel resolution and never learn the gate refused it.
    """
    try:
        row = conn.execute(
            "SELECT ci.asset_id, cv.qa_json FROM content_items ci "
            "LEFT JOIN content_variants cv "
            "  ON cv.content_item_id = ci.id AND cv.is_selected "
            "WHERE ci.id = %s",
            (content_item_id,),
        ).fetchone()
        if row is None:
            return
        asset_id, qa_json = row
        verdicts = qa_json if isinstance(qa_json, dict) else {}
        if not _safety_gate_refused(verdicts):
            return

        resolved = _resolve_channels(conn, int(asset_id), list(channel_handles))
        for channel_id, _platform, _credential_ref in resolved:
            demote(conn, channel_id, reason=DEMOTED_BY_SAFETY_GATE)
    except Exception as exc:  # noqa: BLE001 -- see the docstring
        log_event(
            conn,
            "graduation.demotion_failed",
            content_item_id=content_item_id,
            trigger=DEMOTED_BY_SAFETY_GATE,
            error=f"{type(exc).__name__}: {exc}",
        )


def _format_unsupported_on(platform: str, content_format: str | None) -> str | None:
    """
    Why this channel's platform cannot take this item's FORMAT, or None.

    2026-10-06, with the carousel. `ops/publish_tick._targets_for` already
    filters by format, but it is one caller of three: the dashboard's
    `resolve_pending_approval` builds its handles from EVERY active channel and
    `cmd_submit_variant` takes whatever the operator typed. Neither filtered,
    so a carousel (or an Instagram-only `story_video`) could be sent to
    Facebook, and the refusal would have come from the bridge after the
    operator said yes. Refused here instead, per channel, before any payload is
    built -- the one walk all three variant paths share.

    The rule is narrow on purpose: refuse only a format the catalogue KNOWS
    (it is some platform's entry) on a platform whose catalogue exists and does
    not list it. No format (a hand-written item), an unknown platform, and a
    format no catalogue has ever named all pass exactly as before -- the last
    because older vocabularies carry free-text formats (`static_image`,
    `text_graphic`) from before the catalogue, and refusing those everywhere is
    a different decision from refusing a carousel on Facebook.
    """
    name = str(content_format or "").strip().lower()
    if not name:
        return None
    catalogue = formats_for(platform)
    if not catalogue or name in catalogue:
        return None
    if not any(name in other for other in PLATFORM_FORMATS.values()):
        return None
    return (
        f"format {name!r} is not one {platform} can publish (its catalogue: "
        f"{sorted(catalogue)}). Refused for this channel before the operator "
        f"is asked, rather than by the bridge after."
    )


def _variant_channel_plan(
    conn: Any,
    *,
    content_item_id: int,
    item: Mapping[str, Any],
    resolved: Sequence[tuple[int, str, str | None]],
    privacy_level: str,
    adapter_for: Callable[[ChannelTarget, str | None], Any] | None,
    skip_unattended: bool = False,
) -> tuple[dict[int, ChannelResult], dict[int, Any], list[ChannelTarget]]:
    """
    The two pre-approval refusal passes, once, for every variant-publishing path.

    Extracted 2026-09-11 when a THIRD caller arrived (`publish_approved_variant`
    -- the late-tap pickup and the bounded auto-retry). `submit_variant` and
    `resolve_pending_approval` each carried a copy of this loop, and their own
    comments already named the risk: "a second place for the AI-disclosure flag
    to be got wrong -- and the one whose tests nobody has written". Three
    copies would have made it true. `post_info_for` remains the ONLY payload
    construction site; this function only walks the channels.

    `skip_unattended` is `resolve_pending_approval`'s belt-to-braces re-read of
    REQ-028's gate at the moment of publishing; the CLI path does not take it,
    exactly as before the extraction.

    D-71 rides here: the per-post first comment is derived per channel (the
    asset record's `link_in_first_comment` switches are per-platform) and
    handed to `post_info_for`, which is where the Facebook caption picks up
    its link-in-comments pointer.
    """
    targets: list[ChannelTarget] = []
    refusals: dict[int, ChannelResult] = {}
    for channel_id, platform, _credential_ref in resolved:
        if skip_unattended and autonomy_level_for(conn, channel_id) == UNATTENDED:
            continue
        unsupported = _format_unsupported_on(platform, item.get("format"))
        if unsupported:
            refusals[channel_id] = _refuse_channel(
                conn,
                content_item_id=content_item_id,
                channel_id=channel_id,
                platform=platform,
                reason="format_not_supported",
                error=unsupported,
            )
            continue
        caption = item["caption"]
        try:
            campaign = _campaign_text_for(conn, item, platform)
        except Exception as exc:  # noqa: BLE001 -- a bad link is refused, never posted
            refusals[channel_id] = _refuse_channel(
                conn,
                content_item_id=content_item_id,
                channel_id=channel_id,
                platform=platform,
                reason="tracking_link_invalid",
                error=f"{type(exc).__name__}: {exc}",
            )
            continue
        if campaign is not None:
            caption, first_comment = campaign
        else:
            first_comment = _first_comment_for(
                conn,
                asset_id=int(item["asset_id"]),
                attribution_url=item.get("attribution_url"),
                platform=platform,
            )
            if first_comment:
                caption = _caption_with_comment_pointer(
                    conn, int(item["asset_id"]), caption, first_comment
                )
        try:
            post_info = post_info_for(
                conn,
                platform=platform,
                caption=caption,
                kind=item["kind"],
                # The calendar's format decides the PLACEMENT -- a story_image
                # is a Story and a reel is not. `None` for a hand-written item,
                # which has no calendar row, and the payload is then exactly
                # what it was before placements existed.
                content_format=item["format"],
                privacy_level=privacy_level,
                content_uuid=item["content_uuid"],
                first_comment=first_comment,
                # A carousel's slides (2026-10-06); None for single media, and
                # the payload is then byte-identical to what it was before.
                media_paths=item.get("media_paths"),
            )
        except PlatformError as exc:
            refusals[channel_id] = _refuse_channel(
                conn,
                content_item_id=content_item_id,
                channel_id=channel_id,
                platform=platform,
                reason="payload_refused",
                error=str(exc),
            )
            continue
        targets.append(
            ChannelTarget(
                channel_id=channel_id, platform=platform, post_info=post_info
            )
        )

    adapters = _adapters_for(conn, targets, resolved, adapter_for)
    publishable: list[ChannelTarget] = []
    for target in targets:
        adapter = adapters.get(target.channel_id)
        if isinstance(adapter, UnconfiguredAccount):
            refusals[target.channel_id] = _refuse_channel(
                conn,
                content_item_id=content_item_id,
                channel_id=target.channel_id,
                platform=target.platform,
                reason="account_not_configured",
                error=adapter.reason,
            )
            continue
        # A trending catalogue track on Instagram Reels (operator 2026-10-08),
        # found through THIS channel's adapter -- the real bridge in production,
        # a fake without a catalogue in tests -- and attached by the payload
        # module. None (no catalogue, wrong format, any error) leaves the
        # payload exactly as built.
        audio = _trending_audio_for(conn, adapter=adapter, platform=target.platform,
                                    content_format=item.get("format"), seed=item.get("content_uuid"))
        if audio:
            from connectors.payload_builders import with_instagram_audio

            target = ChannelTarget(channel_id=target.channel_id, platform=target.platform,
                                   post_info=with_instagram_audio(target.post_info, audio))
        elif str(target.platform).lower() == "instagram" and str(item.get("format") or "").lower() == "reel":
            # No catalogue track (an Instagram-Login account, 2026-10-13): name
            # the Reel's own sound -- the baked soundtrack -- after the brand.
            name = _audio_name_for(conn, item.get("asset_id"))
            if name:
                from connectors.payload_builders import with_instagram_audio_name

                target = ChannelTarget(channel_id=target.channel_id, platform=target.platform,
                                       post_info=with_instagram_audio_name(target.post_info, name))
        publishable.append(target)
    return refusals, adapters, publishable


def _notify_auto_published(
    conn: Any,
    notifier: Any,
    content_item_id: int,
    item: dict,
    publishable: Sequence[ChannelTarget],
    results: Sequence[ChannelResult],
) -> None:
    """
    Tell the operator an unattended post went out. The only signal they get.

    Grounded in what REACHED the platform, not in intent: a channel counts as
    posted iff it came back with a `platform_post_id`, so a caption that says
    "posted to Facebook" is never written for a channel that failed. Both
    halves are reported -- a silent failure on the unattended path is exactly
    the 3am surprise this notification exists to prevent.

    A `publish.auto_published` event is always written (the durable record);
    the Telegram page is best-effort on top of it, because the post has already
    happened and no notifier outage can or should undo it.
    """
    platform_by_channel = {t.channel_id: t.platform for t in publishable}
    posted = [r for r in results if getattr(r, "platform_post_id", None)]
    failed = [r for r in results if not getattr(r, "platform_post_id", None)]

    log_event(
        conn,
        "publish.auto_published",
        content_item_id=content_item_id,
        content_uuid=item.get("content_uuid"),
        posted=[
            {"channel_id": r.channel_id, "platform": platform_by_channel.get(r.channel_id)}
            for r in posted
        ],
        failed=[
            {"channel_id": r.channel_id, "reason": r.reason or r.error}
            for r in failed
        ],
    )

    caption = (item.get("caption") or "").strip()
    preview = caption if len(caption) <= 160 else caption[:157] + "..."
    lines = [
        f"✓ {platform_by_channel.get(r.channel_id, '?')} (post {r.platform_post_id})"
        for r in posted
    ] + [
        f"✗ {platform_by_channel.get(r.channel_id, '?')}: {r.reason or r.error}"
        for r in failed
    ]
    title = (
        f"Auto-published item {content_item_id}"
        if posted
        else f"Auto-publish FAILED for item {content_item_id}"
    )
    body = "\n".join(lines) + (f"\n\n{preview}" if preview else "")

    try:
        notifier.page(title, body, content_item_id=content_item_id)
    except Exception:  # noqa: BLE001
        logger.exception(
            "auto-publish notification failed for item %s; the post(s) still "
            "went out and publish.auto_published records it",
            content_item_id,
        )


def submit_variant(
    conn: Any,
    *,
    content_item_id: int,
    channel_handles: Sequence[str],
    notifier: Any,
    adapter_for: Callable[[ChannelTarget, str | None], Any] | None = None,
    upload: Callable[[str, str | None], str] | None = None,
    privacy_level: str = SELF_ONLY,
    crash_at: str | None = None,
    max_polls: int = 10,
) -> SubmitResult:
    """
    Approve and publish an EXISTING pipeline-made item's selected variant.

    The variant-aware twin of `run_submit`, and the difference is one line of
    intent: `run_submit` INSERTS the `content_items` and `content_variants` rows
    it publishes, which is exactly what this must not do. The rows already
    exist, the bytes already exist, the gates already ran and the words were
    already judged. Creating a second variant here would publish something the
    gates never saw.

    Everything downstream is unchanged: the same payload construction site, the
    same guard, the same approval, the same `publish_item`. Phase 3 FEEDS the
    publish path; it does not modify it, so a generated post and a hand-written
    one travel identically from `approve_and_begin` onward.

    Four structural refusals run BEFORE `approve_and_begin` (T-03-21). They are
    early for the same reason `run_submit`'s payload and adapter refusals are:
    an operator must never be paged to authorise a post that cannot legally or
    structurally happen. Each raises rather than returning a refused result,
    because unlike a per-channel refusal these are properties of the ITEM and
    no channel could succeed.

    Raises:
        NoSelectedVariant: nothing is selected, or it has no bytes/caption.
        VariantNotGated: `qa_json` is missing one of the five REQ-018 gates.
        VariantGateFailed: a gate ran and refused, or was skipped.
        VariantNotGenerated: the media has no `generation_jobs` lineage (D-50).
    """
    if not channel_handles:
        raise ValueError("at least one channel handle is required")

    # REQ-028's demotion trigger. The refusal below is UNCHANGED -- same
    # exception, same message, same callers -- and the demotion is an added side
    # effect on the way past. This is the only place in the codebase where a
    # safety-gate refusal is detected, which is why it is also the only place it
    # can cost a channel its autonomy.
    try:
        item = _publishable_variant(conn, content_item_id)
    except VariantGateFailed:
        _demote_on_safety_gate_failure(conn, content_item_id, channel_handles)
        raise

    resolved = _resolve_channels(conn, item["asset_id"], channel_handles)

    # -- the two pre-approval refusal passes, shared with every variant path --
    # `post_info_for` is the ONLY construction site, and REQ-029 is enforced
    # there and nowhere else on the publish path; `_variant_channel_plan` is
    # the one walk over the channels, so a variant-specific payload branch
    # cannot exist to be got wrong.
    refusals, adapters, publishable = _variant_channel_plan(
        conn,
        content_item_id=content_item_id,
        item=item,
        resolved=resolved,
        privacy_level=privacy_level,
        adapter_for=adapter_for,
    )

    if not publishable:
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            ("refused", content_item_id),
        )
        return SubmitResult(
            content_item_id=content_item_id,
            content_uuid=item["content_uuid"],
            approval=None,
            results=_in_request_order(resolved, refusals, []),
        )

    preview = approval_preview(content_item_id, item["caption"], publishable)

    # AUTONOMY BRANCH (2026-09-12). If EVERY publishable target is `unattended`,
    # the operator has authorised posting without being asked, so this skips the
    # Telegram round trip and publishes on the autonomy decision. `all`, not
    # `any`: a single gated channel in the set means a human still owns the
    # decision for the whole item, and the conservative reading of a mixed set
    # is to ask. An empty `publishable` cannot reach here (returned above), so
    # `all(...)` over it is never a vacuous True.
    all_unattended = all(
        autonomy_level_for(conn, target.channel_id) == UNATTENDED
        for target in publishable
    )

    if all_unattended:
        approval = approve_and_publish_unattended(
            conn,
            content_item_id,
            publishable,
            text=preview,
            media_path=item["asset_path"],
            media_paths=item.get("media_paths"),
        )
    else:
        approval = approve_and_begin(
            conn,
            content_item_id,
            publishable,
            notifier,
            # `item['asset_path']` is the SELECTED variant's file -- the same one
            # `publish.upload.upload_asset` is about to send -- so the operator
            # approves the bytes, not a description of them.
            text=preview,
            media_path=item["asset_path"],
            # Every slide of a carousel, so the operator approves the whole
            # post rather than its cover (2026-10-06). None for single media.
            media_paths=item.get("media_paths"),
            max_polls=max_polls,
        )

    conn.execute(
        "UPDATE content_items SET status = %s WHERE id = %s",
        ("approved", content_item_id),
    )

    results = publish_item(
        conn,
        content_item_id,
        publishable,
        adapters,
        upload if upload is not None else upload_asset,
        crash_at=crash_at,
        attempts=approval.attempts,
    )

    if all_unattended:
        # The operator is not in the approval loop, so the ONLY signal a post
        # went out is this notification. Best-effort: a Telegram outage must not
        # undo a post that already happened (REQ-001's one-way door -- the post
        # exists and cannot be unpublished), nor fail the tick for the siblings
        # behind it, so a send failure is logged and swallowed.
        _notify_auto_published(
            conn, notifier, content_item_id, item, publishable, results
        )

    return SubmitResult(
        content_item_id=content_item_id,
        content_uuid=item["content_uuid"],
        approval=approval,
        results=_in_request_order(resolved, refusals, results),
    )


def _publishable_variant(conn: Any, content_item_id: int) -> dict:
    """
    Read the selected variant and refuse anything unpublishable. One query.

    The gate enforcement here is the LAST place a machine-made artifact can be
    stopped, and it is structural rather than advisory: `qa_gates.all_passed` is
    the authority, so a future change to what "passed" means cannot be bypassed
    by the enumerated reasons below going stale. The enumeration exists only so
    the refusal names WHICH gate for an operator.
    """
    # `qa_gates` is imported here, not at module scope, deliberately. This
    # module is Phase 2's publish entry point and every other import in it is a
    # publish-path dependency; a top-level generation import would make the
    # hand-written `run_submit` path depend on the generation package being
    # loadable, which is a coupling the CLI does not need.
    from generation.qa_gates import (
        BLOCKING_GATES,
        COMPLIANCE_KEY,
        GATE_ORDER,
        all_passed,
    )

    row = conn.execute(
        """
        SELECT ci.asset_id, ci.uuid::text, ci.kind,
               cv.id, cv.asset_path, cv.caption_text, cv.qa_json,
               cv.generation_job_id,
               EXISTS (
                 SELECT 1 FROM generation_jobs gj
                  WHERE gj.id = cv.generation_job_id
                    AND gj.variant_id = cv.id
               ) AS has_lineage,
               at.format,
               cv.attribution_url,
               cv.media_paths,
               ci.planned_for,
               at.template_id,
               at.topic_cluster
          FROM content_items ci
          LEFT JOIN content_variants cv
            ON cv.content_item_id = ci.id AND cv.is_selected
          LEFT JOIN content_attributes at ON at.content_item_id = ci.id
         WHERE ci.id = %s
         ORDER BY cv.id
         LIMIT 1
        """,
        (content_item_id,),
    ).fetchone()
    if row is None:
        raise LookupError(f"no content_items row with id={content_item_id}")

    (
        asset_id,
        content_uuid,
        kind,
        variant_id,
        asset_path,
        caption_text,
        qa_json,
        generation_job_id,
        has_lineage,
        content_format,
        attribution_url,
        media_paths,
        planned_for,
        template_id,
        topic_cluster,
    ) = row

    if variant_id is None:
        raise NoSelectedVariant(
            f"content item {content_item_id} has no selected variant. "
            f"`is_selected` is computed from the gates and from nothing else, "
            f"so 'nothing is selected' means either the gates have not run or "
            f"they refused -- neither is a state to publish from."
        )
    if not asset_path:
        raise NoSelectedVariant(
            f"variant {variant_id} has no asset_path. There are no bytes to "
            f"publish; the pipeline writes this column only after the upload."
        )
    if not (caption_text or "").strip():
        raise NoSelectedVariant(
            f"variant {variant_id} has no caption_text. D-49 puts the AI "
            f"disclosure in the CAPTION, so publishing an empty one would drop "
            f"the only disclosure control this project actually trusts."
        )
    media_paths = _require_carousel_media(
        variant_id=variant_id,
        kind=kind,
        content_format=content_format,
        asset_path=asset_path,
        media_paths=media_paths,
    )

    # D-50, and it is the reason this function exists at all. Library media --
    # a Miro reference asset, a stock image, anything a human dropped into the
    # bucket -- is a STYLE BASIS and is never republished. The only evidence
    # that bytes came out of this pipeline is a generation_jobs row pointing at
    # this exact variant, so that is what is required. A hand-written post from
    # `run_submit` has no such row and is correctly refused here: `run_submit`
    # remains its path.
    if generation_job_id is None or not has_lineage:
        raise VariantNotGenerated(
            f"variant {variant_id} has no generation_jobs lineage "
            f"(generation_job_id={generation_job_id!r}). Only media this "
            f"pipeline generated may be published (D-50): library and reference "
            f"assets are a style basis, never a post. Use `run_submit` for a "
            f"hand-made item, which records itself as hand-made."
        )

    verdicts = qa_json if isinstance(qa_json, dict) else {}
    missing = [gate for gate in GATE_ORDER if gate not in verdicts]
    if missing:
        raise VariantNotGated(
            f"variant {variant_id} is missing gate verdicts {missing}. A gate "
            f"that never ran is not a gate that passed -- REQ-018's whole edge "
            f"case is that 'we did not get around to checking' must not read as "
            f"a pass."
        )
    # BLOCKING_GATES, not GATE_ORDER -- the same set `all_passed` reads.
    #
    # THE BUG THIS FIXES, 2026-09-18 23:28. This enumeration iterated every gate
    # in GATE_ORDER, so an ADVISORY failure refused the publish. word-match item
    # 76's variant was generated, scored, SELECTED by `all_passed` (which had
    # already been switched to the blocking set), and then refused here three
    # times until `publish.gave_up` marked the item terminal. A paid render,
    # chosen by the pipeline and thrown away by the publisher, because the two
    # halves disagreed about what "passed" means.
    #
    # The comment below calls `all_passed` "the single authority, checked last".
    # That was not true while this list could raise first, and this is what
    # makes it true again: the enumeration is for the operator's MESSAGE and
    # must never be able to refuse something the authority would allow.
    #
    # `missing` above still reads GATE_ORDER, deliberately. An advisory gate is
    # allowed to FAIL; it is not allowed to be absent. A verdict that was never
    # recorded is a gate that never ran, and REQ-018's edge case is that "we did
    # not get around to checking" must not read as a pass -- for the advisory
    # ones too, since their findings are what feed the art direction.
    refused = [
        gate
        for gate in BLOCKING_GATES
        if verdicts[gate].get("passed") is not True or verdicts[gate].get("skipped")
    ]
    if refused:
        raise VariantGateFailed(
            f"variant {variant_id} failed or skipped gates {refused}. A skipped "
            f"gate counts as a failure here for the same reason a missing one "
            f"does."
        )
    if verdicts.get(COMPLIANCE_KEY, {}).get("passed") is False:
        raise VariantGateFailed(
            f"variant {variant_id}'s caption failed the compliance filter. The "
            f"words are as publishable-or-not as the picture."
        )
    if not all_passed(verdicts):
        # The single authority, checked last. The enumerations above are for the
        # operator's message; this is what actually decides, so a future change
        # to `all_passed` cannot be routed around by an enumeration that has
        # quietly gone out of date.
        raise VariantGateFailed(
            f"variant {variant_id} does not satisfy qa_gates.all_passed."
        )

    return {
        "asset_id": asset_id,
        "content_uuid": content_uuid,
        "kind": kind,
        "variant_id": variant_id,
        "asset_path": asset_path,
        "caption": caption_text,
        # The format the CALENDAR assigned, carried so the payload builder can
        # ask the catalogue what placement it is. `None` for a hand-written
        # item, which has no calendar row and therefore no placement to honour.
        "format": content_format,
        # The per-post tracked link, AS STORED at generation time (D-51). D-71
        # reads it back here so the first comment carries the identical URL the
        # caption was approved with -- rebuilt links can drift.
        "attribution_url": attribution_url,
        # A carousel's ordered slides, validated above; None for single media.
        "media_paths": media_paths,
        # What a campaign link is built from (Blitzmate, 2026-10-21): the
        # post's id, its go-live date and its template family.
        "content_item_id": content_item_id,
        "planned_for": planned_for,
        "template_id": template_id,
        "topic_cluster": topic_cluster,
    }


def _require_carousel_media(
    *,
    variant_id: int,
    kind: Any,
    content_format: Any,
    asset_path: str,
    media_paths: Any,
) -> list[str] | None:
    """
    Hold a carousel to its contract, or refuse it. Returns the slide list.

    2026-10-06. The contract the generator writes (migration 036): ONE image
    item, format `carousel`, whose selected variant carries `media_paths` = 2..10
    local files in order with `media_paths[0] == asset_path`. Checked HERE --
    the last place before the operator is paged -- because the database CHECK
    can bound the array but cannot see the filesystem, and a slide that does not
    exist would otherwise fail at upload, after a human said yes to it.

    Refused in BOTH directions. A `carousel` item with no slides would publish
    as a single still wearing the carousel label, which is the attribute
    pollution the 2026-09-11 catalogue removal was about. Slides on an item that
    is NOT a carousel would publish as a carousel the calendar never planned
    and the learning loop would file under the wrong format. Either way the
    `format` attribute would describe a post that does not exist.

    Single media -- not a carousel, no slides -- returns None and nothing about
    it has changed.
    """
    is_carousel = str(content_format or "").strip().lower() == CAROUSEL_FORMAT
    if media_paths is None and not is_carousel:
        return None

    def refuse(why: str) -> CarouselMediaInvalid:
        return CarouselMediaInvalid(
            f"variant {variant_id} is not a publishable carousel: {why}. The "
            f"contract is one image item, format 'carousel', with "
            f"content_variants.media_paths = 2..10 existing files in order and "
            f"media_paths[0] = asset_path (the cover)."
        )

    if not is_carousel:
        raise refuse(
            f"it carries media_paths but its format is {content_format!r}, not "
            f"'carousel' -- it would publish as a carousel nobody planned"
        )
    if media_paths is None:
        raise refuse(
            "its format is 'carousel' but media_paths is NULL -- it would "
            "publish as a single still under the carousel label"
        )
    if str(kind or "").strip().lower() != "image":
        raise refuse(f"its kind is {kind!r}; a carousel is image slides")
    if not isinstance(media_paths, list) or not 2 <= len(media_paths) <= 10:
        raise refuse(f"media_paths is {media_paths!r}, not a list of 2..10 paths")
    if not all(isinstance(p, str) and p.strip() for p in media_paths):
        raise refuse("media_paths holds an empty or non-text entry")
    if media_paths[0] != asset_path:
        raise refuse(
            f"media_paths[0] is {media_paths[0]!r} but asset_path is "
            f"{asset_path!r}; the cover the operator previews must be slide 1"
        )
    if len(set(media_paths)) != len(media_paths):
        raise refuse("media_paths names the same file twice")
    missing = [p for p in media_paths if not pathlib.Path(p).is_file()]
    if missing:
        raise refuse(f"slide file(s) do not exist: {missing}")
    return list(media_paths)


# ---------------------------------------------------------------------------
# Phase 7 -- resolving an approval a human gave somewhere other than Telegram
# ---------------------------------------------------------------------------


class PayloadChanged(RuntimeError):
    """
    What was approved is not what would publish. Nothing was published.

    APPROVE WHAT WAS SHOWN. The Telegram path publishes the exact `publishable`
    list captured at submit time; the dashboard re-derives it at click time,
    which is a WEAKER consistency guarantee unless something closes the gap.
    This is that something.

    The failure it prevents is NOT a double publish -- REQ-001's chokepoint is
    untouched and still runs. It is the other one, and it is worse because it is
    invisible afterwards: a single, correct, idempotent publish of something the
    operator never saw. If the caption, the selected variant or the active
    channel set changes between the queue row being RENDERED and the operator
    CLICKING approve, they authorised one post and a different one goes out. On
    a live brand channel that is worse than a refusal, and every record left
    behind looks clean.

    Raised, not returned, so 07-02's auto-publish path -- which calls
    `resolve_pending_approval` with no HTML anywhere -- can catch it by name.
    """


#: `approvals.decision` while a human has not answered. NULL is the schema's own
#: "pending" sentinel (`idx_approvals_pending` is a partial index on exactly
#: `decided_at IS NULL`), and it is the ONLY value `resolve_pending_approval`
#: lets through.
_PENDING_DECISION = None

class _UnreadableDecision:
    """
    What a decision that could not be read at all resolves to.

    A distinct object rather than `None`, so "the column was missing from the
    row" can never be mistaken for "the operator has not answered yet" -- the
    two look identical under a `.get(key)` with no default, and only one of them
    is safe to publish. It names itself in the refusal message rather than
    printing an object address, because the operator reading that sentence needs
    to know the row could not be read, not where it lived in memory.
    """

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover -- trivial
        return "unreadable"

    __str__ = __repr__


_UNREADABLE_DECISION = _UnreadableDecision()


def _fingerprint(state: Mapping[str, Any]) -> str:
    """
    A stable hash over everything that decides WHAT publishes.

    Stability is a correctness property here, not tidiness. A hash incorporating
    a timestamp, dict iteration order or an object id would differ between
    render and submit for an UNCHANGED payload, so every honest click would be
    told the content changed -- and the tempting fix for an unusable dashboard
    is to weaken the check. Hence `sort_keys`, an explicit separator, and only
    values read from columns.

    The material is the resolved payload identity: the item and its UUID, the
    selected variant, the bytes, the caption, and the channel set with each
    channel's platform and autonomy level. Autonomy is in here deliberately -- a
    channel promoted to `unattended` between render and click DROPS OUT of the
    publishable set, so the operator's "approve these two" would silently become
    "publish one", which is exactly the class of surprise this guards.
    """
    material = {
        "content_item_id": state["content_item_id"],
        "content_uuid": state["content_uuid"],
        "kind": state["kind"],
        "variant_id": state["variant_id"],
        "caption": state["caption_text"],
        "asset_path": state["asset_path"],
        "channels": [
            [int(c["channel_id"]), str(c["platform"]), str(c["autonomy_level"])]
            for c in state["channels"]
        ],
    }
    # A carousel's slides decide WHAT publishes as much as the cover does -- a
    # slide swapped between render and click is a different post. Added ONLY
    # when present (2026-10-06): a single-media state has no such key, so its
    # material, and therefore every pending single-media fingerprint already
    # rendered on a dashboard, is byte-identical to before migration 036.
    if state.get("media_paths") is not None:
        material["media_paths"] = list(state["media_paths"])
    encoded = json.dumps(material, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


#: ONE query for a whole page of pending approvals, channels aggregated in the
#: database rather than fetched per row.
#:
#: Supabase is across the network and per-row chatter is the cost model this
#: project was told to design around -- and the queue is the worst place to get
#: that wrong, because it is the page the operator loads most. `json_agg` over a
#: correlated subquery keeps it at one round trip regardless of how many
#: channels each asset has. `idx_approvals_pending` (a partial index on exactly
#: `decided_at IS NULL`) serves the WHERE clause.
_APPROVAL_STATE_SQL = """
    SELECT a.id, a.requested_at, ci.id, ci.uuid::text, ci.kind, ci.asset_id,
           cv.id, cv.caption_text, cv.asset_path, a.decision,
           COALESCE((
             SELECT json_agg(
                      json_build_object(
                        'channel_id', c.id,
                        'platform', c.platform,
                        'handle', c.handle,
                        'autonomy_level', c.autonomy_level
                      ) ORDER BY c.id
                    )
               FROM channels c
              WHERE c.asset_id = ci.asset_id AND c.status = 'active'
           ), '[]'::json),
           cv.media_paths
      FROM approvals a
      JOIN content_items ci ON ci.id = a.content_item_id
      LEFT JOIN content_variants cv
        ON cv.content_item_id = ci.id AND cv.is_selected
"""


def _approval_states(
    conn: Any, *, approval_id: int | None = None, pending_only: bool = True
) -> list[dict]:
    """Rows of approval payload state. One query, whatever the row count."""
    sql = _APPROVAL_STATE_SQL
    params: list[Any] = []
    clauses = []
    if pending_only:
        clauses.append("a.decided_at IS NULL")
    if approval_id is not None:
        clauses.append("a.id = %s")
        params.append(approval_id)
    if clauses:
        sql += " WHERE " + " AND ".join(clauses)
    sql += " ORDER BY a.requested_at, a.id"

    states = []
    for row in conn.execute(sql, tuple(params)).fetchall():
        channels = row[10] or []
        states.append(
            {
                "approval_id": row[0],
                "requested_at": row[1],
                "content_item_id": row[2],
                "content_uuid": row[3],
                "kind": row[4],
                "asset_id": row[5],
                "variant_id": row[6],
                "caption_text": row[7],
                "asset_path": row[8],
                # The half of an approval the HUMAN made. Selected in the same
                # statement rather than fetched again at click time -- Supabase
                # is across the network, and a guard that costs a second round
                # trip is a guard somebody eventually moves for latency.
                # Deliberately NOT part of `_fingerprint`: the fingerprint
                # answers "is this still the post they read?", the decision
                # answers "did they say yes?", and conflating them would make a
                # rejection look like a payload change. See CR-02.
                "decision": row[9],
                # The channels the operator is being asked about. An
                # `unattended` channel published at submit time without asking,
                # so re-offering it here would invite the operator to approve
                # something already live -- and the click would come back
                # "refused: already published", an answer to a question they
                # were invited to ask.
                "channels": [
                    c for c in channels if c.get("autonomy_level") != UNATTENDED
                ],
                # A carousel's ordered slides (migration 036); None for single
                # media, which `_fingerprint` then leaves out of its material.
                "media_paths": row[11],
            }
        )
    return states


def pending_approval_rows(conn: Any) -> list[dict]:
    """
    Every approval awaiting a human, with its payload fingerprint. One query.

    The fingerprint is computed here, at RENDER time, from the same state the
    row displays -- which is what makes it a real optimistic-concurrency check
    rather than a hash of whatever is true at click time.
    """
    rows = []
    for state in _approval_states(conn, pending_only=True):
        if not state["channels"]:
            # Nothing left to publish to. Not shown, for the same reason an
            # unattended channel is not shown: there is no action to offer.
            continue
        rows.append({**state, "fingerprint": _fingerprint(state)})
    return rows


def approval_payload_fingerprint(conn: Any, approval_id: int) -> str:
    """The fingerprint for one approval. Raises `LookupError` if it has none."""
    states = _approval_states(conn, approval_id=approval_id, pending_only=False)
    if not states:
        raise LookupError(f"no approvals row with id={approval_id}")
    return _fingerprint(states[0])


def resolve_pending_approval(
    conn: Any,
    approval_id: int,
    *,
    decided_via: str,
    expected_fingerprint: str | None,
    adapter_for: Callable[[ChannelTarget, str | None], Any] | None = None,
    upload: Callable[[str, str | None], str] | None = None,
    privacy_level: str = SELF_ONLY,
    crash_at: str | None = None,
) -> SubmitResult:
    """
    Publish an approval a human has already given, through the existing path.

    This is the ONE function the dashboard's approve route may call for the
    write path. It must not -- and does not -- reach into `db/outbox.py` or
    write `publications` itself: the tail below is the identical
    `approve_and_begin_now` -> `publish_item` pair that `submit_variant` uses,
    so the dashboard is a second CALLER of REQ-001's chokepoint rather than a
    second implementation of it.

    The approval row is looked up WITHOUT requiring `decided_at IS NULL` in the
    SQL, and that is still deliberate -- but it is no longer unguarded. The
    original reasoning was that a dashboard-side "already decided?" check would
    reimplement REQ-001 in the layer least able to get it right, and that a
    replayed click travelling the real path meets `publish.guard`'s
    `AlreadyPublished`. That covers exactly one case: an approval that already
    PUBLISHED. It never covered a REJECTED one, which leaves no `publications`
    row and no marker, so nothing downstream had anything to refuse against
    (CR-02, 2026-09-08). The row is therefore still fetched in one query, and
    the DECISION is checked here -- at the chokepoint every approval origin
    reaches, not in a route.

    Raises:
        LookupError: no such approval row.
        ApprovalAlreadyDecided: the row is not pending. `decision IS NULL` is
            the only state that proceeds; rejected, approved, an unrecognised
            value and an unreadable one all take the SAME branch, for the reason
            absence and mismatch share the fingerprint's branch.
        PayloadChanged: the fingerprint is absent or does not match what would
            publish now. See that class -- absence and mismatch take the SAME
            branch on purpose.
        VariantNotPublishable and subclasses: as `submit_variant`, unchanged.
    """
    states = _approval_states(conn, approval_id=approval_id, pending_only=False)
    if not states:
        raise LookupError(f"no approvals row with id={approval_id}")
    state = states[0]
    content_item_id = int(state["content_item_id"])

    # -- APPROVE WHAT THEY DECIDED ------------------------------------------
    # Checked BEFORE the fingerprint, because it is the more fundamental
    # refusal and because in the case that motivated it the fingerprint passes:
    # `_fingerprint` hashes the payload and the channels' autonomy levels, not
    # the decision, and after migration 017 a rejection's demotion is a no-op on
    # an already-gated channel -- so the hash of a rejected approval is
    # byte-identical to the one the operator was shown. "Approve what was shown"
    # guarded the payload; this guards the half a human actually made.
    #
    # An ALLOWLIST. `_PENDING_DECISION` (NULL) is the only value that proceeds,
    # and a decision this code cannot read at all resolves to
    # `_UNREADABLE_DECISION`, which is not pending and so takes the identical
    # refusal. Written the other way round -- `if decision == "rejected"` -- a
    # future vocabulary, a casing difference or a query that stopped selecting
    # the column would each restore the permissive default this project already
    # paid for once (T-06-15).
    decision = state.get("decision", _UNREADABLE_DECISION)
    if decision is not _PENDING_DECISION:
        log_event(
            conn,
            "publish.refused",
            reason="already_decided",
            approval_id=approval_id,
            content_item_id=content_item_id,
            decided_via=decided_via,
            decision=str(decision),
        )
        raise ApprovalAlreadyDecided(
            f"already_decided: approval {approval_id} is not pending -- it "
            f"already carries the decision {str(decision)!r}. Nothing was "
            f"published. A decision is not a stale row: if this item should go "
            f"out, submit it again and let a human be asked once more.",
            decision=decision,
        )

    # -- APPROVE WHAT WAS SHOWN ---------------------------------------------
    # Absence first, and it is not a shortcut: "no fingerprint supplied" and
    # "fingerprint mismatch" select the same rows and must take the same
    # branch. If absence were allowed through, a forged or hand-built request
    # would simply omit the field, and the check would protect only the
    # well-behaved caller that did not need protecting. This project has
    # already paid once for a permissive default that read a missing key as a
    # pass (T-06-15).
    actual = _fingerprint(state)
    if not expected_fingerprint or expected_fingerprint != actual:
        log_event(
            conn,
            "publish.payload_changed",
            approval_id=approval_id,
            content_item_id=content_item_id,
            decided_via=decided_via,
            supplied=expected_fingerprint or None,
            actual=actual,
        )
        raise PayloadChanged(
            f"payload_changed: approval {approval_id} was rendered against a "
            f"different payload than the one that would publish now "
            f"(supplied={expected_fingerprint or 'none'}, actual={actual}). "
            f"Nothing was published. Re-read the row and approve it again."
        )

    # Platform-qualified so `_resolve_channels` can never be ambiguous: one
    # brand legitimately uses the same @name on several platforms, and the
    # unqualified form is exactly what sent a post to the wrong channel on
    # 2026-08-31. Built BEFORE the gate check so the demotion below has the
    # channel set even when the item never becomes publishable.
    handles = [f"{c['platform']}:{c['handle']}" for c in state["channels"]]

    # Same REQ-028 trigger as `submit_variant`, at the dashboard's own entry
    # point. Both approval origins reach the gate through
    # `_publishable_variant`, so both must reach the demotion through it too --
    # a safety failure that costs a channel its autonomy on the CLI path and not
    # on the dashboard path would make the governance rule depend on which
    # button the operator pressed.
    try:
        item = _publishable_variant(conn, content_item_id)
    except VariantGateFailed:
        _demote_on_safety_gate_failure(conn, content_item_id, handles)
        raise

    if not handles:
        raise VariantNotPublishable(
            f"approval {approval_id} has no gated channel left to publish to. "
            f"Every active channel on this asset is `unattended`, so the post "
            f"was published at submit time without asking."
        )
    resolved = _resolve_channels(conn, int(state["asset_id"]), handles)

    # -- the two pre-approval refusal passes, shared with every variant path --
    # `post_info_for` is the ONLY construction site, and REQ-002/REQ-029 are
    # enforced there and nowhere else on the publish path. `skip_unattended` is
    # REQ-028's gate, re-read at the moment of publishing rather than trusted
    # from the render: it is in the fingerprint too, so a change since render
    # has already refused above -- this is the belt to that braces, and cheap.
    refusals, adapters, publishable = _variant_channel_plan(
        conn,
        content_item_id=content_item_id,
        item=item,
        resolved=resolved,
        privacy_level=privacy_level,
        adapter_for=adapter_for,
        skip_unattended=True,
    )

    if not publishable:
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            ("refused", content_item_id),
        )
        return SubmitResult(
            content_item_id=content_item_id,
            content_uuid=item["content_uuid"],
            approval=None,
            results=_in_request_order(resolved, refusals, []),
        )

    # The identical two-function tail the CLI path uses. Nothing between them.
    approval = approve_and_begin_now(
        conn,
        approval_id,
        content_item_id,
        publishable,
        decided_via=decided_via,
    )
    conn.execute(
        "UPDATE content_items SET status = %s WHERE id = %s",
        ("approved", content_item_id),
    )
    results = publish_item(
        conn,
        content_item_id,
        publishable,
        adapters,
        upload if upload is not None else upload_asset,
        crash_at=crash_at,
        attempts=approval.attempts,
    )
    return SubmitResult(
        content_item_id=content_item_id,
        content_uuid=item["content_uuid"],
        approval=approval,
        results=_in_request_order(resolved, refusals, results),
    )


def publish_approved_variant(
    conn: Any,
    *,
    content_item_id: int,
    channel_handles: Sequence[str],
    adapter_for: Callable[[ChannelTarget, str | None], Any] | None = None,
    upload: Callable[[str, str | None], str] | None = None,
    privacy_level: str = SELF_ONLY,
    crash_at: str | None = None,
) -> SubmitResult:
    """
    Publish an item whose approval a human ALREADY gave -- no asking, no poll.

    Two callers, both from `ops/publish_tick.py`, and neither can use the
    existing entry points:

      * the LATE-TAP pickup: `_record_stray_decision` wrote `decision =
        'approved'` on the row after the asking process had moved on, so
        `resolve_pending_approval` -- whose allowlist rightly refuses any row
        that is not pending -- cannot touch it, and `submit_variant` would
        page the operator to re-answer a question they already answered.
      * the BOUNDED AUTO-RETRY of a provably-pre-platform failure (an upload
        that never produced a URL cleared its own marker -- WINDOWS #20), where
        the decision is equally already made.

    The tail is `begin_intents_for_decided` -> `publish_item`: markers still
    commit before any platform call, the guard still runs first, and a channel
    that already published is refused by REQ-001's chokepoint (whose refusal
    now also clears the fresh marker it was staged with). What this path lacks
    is D-39's decision+markers single transaction -- see
    `begin_intents_for_decided` for exactly what that does and does not cost.

    Raises `LookupError` when no approved approvals row exists: this function
    publishes decisions, it does not infer them.
    """
    if not channel_handles:
        raise ValueError("at least one channel handle is required")

    row = conn.execute(
        "SELECT id FROM approvals WHERE content_item_id = %s "
        "AND decision = 'approved' ORDER BY id DESC LIMIT 1",
        (content_item_id,),
    ).fetchone()
    if row is None:
        raise LookupError(
            f"content item {content_item_id} has no approvals row with "
            f"decision='approved'; nothing here may publish without one"
        )
    approval_id = int(row[0])

    # The same four structural refusals as `submit_variant`, same REQ-028
    # demotion trigger -- an approval does not exempt an item from the gates,
    # it postpones the publish past them.
    try:
        item = _publishable_variant(conn, content_item_id)
    except VariantGateFailed:
        _demote_on_safety_gate_failure(conn, content_item_id, channel_handles)
        raise

    resolved = _resolve_channels(conn, item["asset_id"], channel_handles)

    refusals, adapters, publishable = _variant_channel_plan(
        conn,
        content_item_id=content_item_id,
        item=item,
        resolved=resolved,
        privacy_level=privacy_level,
        adapter_for=adapter_for,
    )

    if not publishable:
        conn.execute(
            "UPDATE content_items SET status = %s WHERE id = %s",
            ("refused", content_item_id),
        )
        return SubmitResult(
            content_item_id=content_item_id,
            content_uuid=item["content_uuid"],
            approval=None,
            results=_in_request_order(resolved, refusals, []),
        )

    outcome = begin_intents_for_decided(
        conn, approval_id, content_item_id, publishable
    )
    conn.execute(
        "UPDATE content_items SET status = %s WHERE id = %s",
        ("approved", content_item_id),
    )
    results = publish_item(
        conn,
        content_item_id,
        publishable,
        adapters,
        upload if upload is not None else upload_asset,
        crash_at=crash_at,
        attempts=outcome.attempts,
    )
    return SubmitResult(
        content_item_id=content_item_id,
        content_uuid=item["content_uuid"],
        approval=outcome,
        results=_in_request_order(resolved, refusals, results),
    )


def _refuse_channel(
    conn: Any,
    *,
    content_item_id: int,
    channel_id: int,
    platform: str,
    reason: str,
    error: str,
) -> ChannelResult:
    """
    Record a pre-approval refusal and surface it as this channel's outcome.

    Logged with the same `publish.refused` category `publish/guard.py` uses, so
    "why did this channel not publish" is one query regardless of which layer
    said no. The MESSAGE is logged here where the guard logs only a reason code,
    and the difference is deliberate: the guard's refusals are a closed
    vocabulary, whereas a builder's refusal carries the specific field and
    requirement the operator has to act on.
    """
    log_event(
        conn,
        "publish.refused",
        reason=reason,
        content_item_id=content_item_id,
        channel_id=channel_id,
        platform=platform,
        error=error,
    )
    return ChannelResult(channel_id, "refused", error=error, reason=reason)


def _in_request_order(
    resolved: Sequence[tuple[int, str, str | None]],
    refusals: dict[int, ChannelResult],
    results: Sequence[ChannelResult],
) -> list[ChannelResult]:
    """One result per requested channel, in the order the operator asked for."""
    published = {result.channel_id: result for result in results}
    ordered: list[ChannelResult] = []
    for channel_id, _platform, _credential_ref in resolved:
        outcome = refusals.get(channel_id) or published.get(channel_id)
        if outcome is not None:
            ordered.append(outcome)
    return ordered


def _adapters_for(
    conn: Any,
    targets: Sequence[ChannelTarget],
    resolved: Sequence[tuple[int, str, str | None]],
    adapter_for: Callable[[ChannelTarget, str | None], Any] | None,
) -> dict[int, Any]:
    """The injected factory if one was supplied, otherwise the production one."""
    if not targets:
        return {}
    if adapter_for is None:
        return production_adapters(conn, [target.channel_id for target in targets])
    credential_refs = {
        channel_id: credential_ref for channel_id, _platform, credential_ref in resolved
    }
    return {
        target.channel_id: adapter_for(target, credential_refs.get(target.channel_id))
        for target in targets
    }


# ---------------------------------------------------------------------------
# Production wiring -- the adapter factory (plan 02-08)
# ---------------------------------------------------------------------------


class UnconfiguredAccount:
    """
    A stand-in for a channel that cannot get an adapter. It refuses everything.

    This is NOT a placeholder adapter, and the distinction is the whole reason
    it is safe to return one. A placeholder stands in for the real thing and may
    appear to work; every method here raises `AccountNotConfigured` naming the
    remediation. Nothing can publish through it, by construction.

    It exists because D-40 makes channels independent acts. `production_adapters`
    could raise for the whole batch instead, but then one channel whose
    `credential_ref` an operator forgot to fill in would take down its siblings'
    perfectly publishable posts -- converting a one-channel configuration error
    into a whole-submit failure. `run_submit` detects these before approval and
    refuses only their own channel; the raising methods are the second line, for
    a caller that skipped the check.
    """

    def __init__(self, channel_id: int, platform: Any, reason: str) -> None:
        self.channel_id = channel_id
        self.platform = platform
        self.reason = reason

    def _refuse(self) -> None:
        raise AccountNotConfigured(self.reason)

    def creator_info(self) -> dict:
        self._refuse()
        raise AssertionError("unreachable")  # pragma: no cover

    def publish(self, **_kwargs: Any) -> dict:
        self._refuse()
        raise AssertionError("unreachable")  # pragma: no cover

    def get_analytics(self, _post_id: str) -> Any:
        self._refuse()
        raise AssertionError("unreachable")  # pragma: no cover


def production_adapters(conn: Any, channel_ids: Sequence[int]) -> dict[int, Any]:
    """
    One `ZernioPublisher` per (account, platform). The real publish wiring.

    RESEARCH Pattern 2: a fresh instance per channel, each closing over ONE
    Zernio `accountId`. Never a shared singleton taking an account argument --
    that would mean widening `PublisherPort.creator_info()`, which takes zero
    parameters, and the widening would ripple into every fake, every test and
    Phase 5's tool wrapper.

    RESEARCH Pattern 3: `accounts.credential_ref` holds the Zernio accountId,
    which is a REFERENCE and not a secret. The one shared `zernio_api_key` stays
    in the machine-scoped store and is fetched by the client at CALL time (D-22),
    so constructing these is secret-free -- which is what lets a test construct
    real instances without a store.

    ONE query for the whole set. Supabase is across the network and per-row
    chatter is the cost model this project was told to design around.

    A channel whose account carries no `credential_ref` gets an
    `UnconfiguredAccount`, never a `ZernioPublisher` built on a placeholder id:
    an adapter pointed at an empty or invented accountId is an adapter that
    publishes somebody else's post or none at all, and both are worse than a
    refusal naming what the operator has to fix.
    """
    wanted = list(channel_ids)
    if not wanted:
        return {}

    rows = conn.execute(
        "SELECT DISTINCT ON (c.id) c.id, c.platform, acc.credential_ref "
        "FROM channels c "
        "LEFT JOIN accounts acc ON acc.channel_id = c.id AND acc.status = 'active' "
        "WHERE c.id = ANY(%s) "
        "ORDER BY c.id, acc.id",
        (wanted,),
    ).fetchall()
    by_channel = {row[0]: (row[1], row[2]) for row in rows}

    missing = [channel_id for channel_id in wanted if channel_id not in by_channel]
    if missing:
        # A channel id with no row at all is a caller bug, not a configuration
        # gap: nothing an operator can record would fix it.
        raise UnknownChannel(f"no channels row(s) with id(s) {missing!r}")

    adapters: dict[int, Any] = {}
    for channel_id in wanted:
        platform, credential_ref = by_channel[channel_id]
        account_id = str(credential_ref).strip() if credential_ref else ""
        if not account_id:
            adapters[channel_id] = UnconfiguredAccount(
                channel_id,
                platform,
                f"channel {channel_id} ({platform}) has no active account with a "
                f"credential_ref, so no Zernio accountId is known for it. Under "
                f"the bridge model credential_ref holds the Zernio accountId "
                f"(a reference, not a secret -- RESEARCH Pattern 3). Fix it with:"
                f"  UPDATE accounts SET credential_ref = '<zernio accountId>' "
                f"WHERE channel_id = {channel_id};  -- the id is on the Zernio "
                f"dashboard's connected-accounts page.",
            )
            continue
        try:
            adapters[channel_id] = ZernioPublisher(
                account_id=account_id, platform=platform
            )
        except ValueError as exc:
            # The constructor refuses an unknown platform loudly. Caught per
            # channel so a typo in one `channels.platform` value cannot take its
            # siblings down with it.
            adapters[channel_id] = UnconfiguredAccount(
                channel_id,
                platform,
                f"channel {channel_id} cannot get a Zernio adapter: {exc!s}",
            )
    return adapters


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_attr_flags(raw: Sequence[str]) -> dict[str, str]:
    """
    `--attr NAME=VALUE` repeated, into the mapping `run_submit` wants.

    Splits on the FIRST `=` only, so a value may contain one. A repeated name
    is an error rather than a last-one-wins overwrite: a shell history where the
    operator edited a flag and left the old copy in place is exactly how the
    wrong attribute gets recorded, and silently taking the second is the version
    of that bug nobody sees.
    """
    parsed: dict[str, str] = {}
    for entry in raw:
        name, sep, value = entry.partition("=")
        if not sep or not name.strip():
            raise AttributesIncomplete(
                f"--attr expects NAME=VALUE; got {entry!r}"
            )
        name = name.strip()
        if name in parsed:
            raise AttributesIncomplete(
                f"--attr {name} was given twice ({parsed[name]!r} then "
                f"{value.strip()!r}); refusing rather than picking one"
            )
        parsed[name] = value.strip()
    return parsed


def cmd_submit(args: argparse.Namespace) -> int:
    handles = [h.strip() for h in args.channels.split(",") if h.strip()]
    if not handles:
        print("submit: --channels must name at least one channel handle", file=sys.stderr)
        return 1

    source = pathlib.Path(args.file)
    if not source.is_file():
        print(f"submit: no such file: {source}", file=sys.stderr)
        return 1

    try:
        attributes = _require_attributes(parse_attr_flags(getattr(args, "attrs", [])))
    except AttributesIncomplete as exc:
        print(f"submit: {exc}", file=sys.stderr)
        return 1

    # The real connection (through the D-05 chokepoint) and the real notifier
    # (through the composition root's fail-closed factory). The adapters and the
    # upload step are NOT passed: omitting them is what engages
    # `production_adapters` and `publish.upload.upload_asset`, so the CLI and the
    # tests differ only in what they inject, never in which code runs.
    with get_conn() as conn:
        notifier = build_notifier()

        result = run_submit(
            conn,
            asset_slug=args.asset,
            file_path=str(source),
            kind=args.kind,
            caption=args.caption,
            channel_handles=handles,
            attributes=attributes,
            notifier=notifier,
            privacy_level=args.privacy_level,
        )

    for channel in result.results:
        print(
            "  channel %s: %s%s"
            % (
                channel.channel_id,
                channel.status,
                f" ({channel.platform_post_id})" if channel.platform_post_id else "",
            )
        )
        if channel.error:
            print("      %s" % channel.error)
    print("content_item_id=%s uuid=%s" % (result.content_item_id, result.content_uuid))
    return 0 if result.ok else 1


def cmd_submit_variant(args: argparse.Namespace) -> int:
    handles = [h.strip() for h in args.channels.split(",") if h.strip()]
    if not handles:
        print(
            "submit-variant: --channels must name at least one channel handle",
            file=sys.stderr,
        )
        return 1

    with get_conn() as conn:
        notifier = build_notifier()
        try:
            result = submit_variant(
                conn,
                content_item_id=args.content_item_id,
                channel_handles=handles,
                notifier=notifier,
                privacy_level=args.privacy_level,
            )
        except VariantNotPublishable as exc:
            # Printed with its reason CODE as well as its message: an operator
            # scripting around this needs something stable to branch on, and
            # the prose is written for a human.
            print(f"submit-variant: refused ({exc.reason}): {exc}", file=sys.stderr)
            return 2

    for channel in result.results:
        print(
            "  channel %s: %s%s"
            % (
                channel.channel_id,
                channel.status,
                f" ({channel.platform_post_id})" if channel.platform_post_id else "",
            )
        )
        if channel.error:
            print("      %s" % channel.error)
    print("content_item_id=%s uuid=%s" % (result.content_item_id, result.content_uuid))
    return 0 if result.ok else 1


def _add_privacy_level(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--privacy-level",
        dest="privacy_level",
        choices=list(PRIVACY_LEVELS),
        default=SELF_ONLY,
        help=(
            "TikTok visibility. Defaults to SELF_ONLY and anything else is "
            "REFUSED until a ('tiktok','public_visibility') capability_probes "
            "row exists (REQ-032/D-32) -- the flag is offered so the operator "
            "can raise it after recording the probe, not so it can be raised "
            "instead of recording one."
        ),
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="ops.submit",
        description="Submit an item to the publish path (D-38).",
    )
    # Subcommands with a DEFAULT: `ops/submit.py --asset ... --file ...` is what
    # Phase 2's operator instructions, its tests and its HANDOFF notes all say,
    # and silently breaking every one of them to add a second verb would be a
    # regression dressed as tidiness. So bare flags still mean `submit`, and
    # `submit-variant` is reached by naming it.
    sub = parser.add_subparsers(dest="command")

    for owner in (parser, sub.add_parser("submit", help="publish a hand-made file")):
        owner.add_argument("--asset", help="asset slug")
        owner.add_argument("--file", help="local path to the asset file")
        owner.add_argument("--kind", choices=list(CONTENT_KINDS))
        owner.add_argument("--caption", help="caption text")
        owner.add_argument("--channels", help="comma-separated channel handles")
        owner.add_argument(
            "--attr",
            action="append",
            default=[],
            metavar="NAME=VALUE",
            dest="attrs",
            help=(
                "one content_attributes value, repeatable. REQ-021 requires all "
                "six of "
                + ", ".join(_REQUIRED_ATTRIBUTE_COLUMNS)
                + " before publish; 'story_type' (video only) and "
                "'template_id' are optional. There is no "
                "default for any of them, because an attribute this tool chose "
                "is indistinguishable, in the table, from one the operator did."
            ),
        )
        _add_privacy_level(owner)

    variant = sub.add_parser(
        "submit-variant",
        help=(
            "publish an EXISTING pipeline-made item's selected variant. Creates "
            "no rows: the gates already judged these bytes and this caption."
        ),
    )
    variant.add_argument(
        "--content-item-id",
        dest="content_item_id",
        type=int,
        required=True,
        help="content_items.id of the generated item",
    )
    variant.add_argument(
        "--channels", required=True, help="comma-separated channel handles"
    )
    _add_privacy_level(variant)

    args = parser.parse_args(argv)

    if args.command == "submit-variant":
        return cmd_submit_variant(args)

    missing = [
        flag
        for flag, value in (
            ("--asset", args.asset),
            ("--file", args.file),
            ("--kind", args.kind),
            ("--caption", args.caption),
            ("--channels", args.channels),
        )
        if not value
    ]
    if missing:
        parser.error(f"submit requires {', '.join(missing)}")
    return cmd_submit(args)


if __name__ == "__main__":
    sys.exit(main())
