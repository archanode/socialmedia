"""
The TikTok publisher fake, grounded in SPIKE-002's transcriptions (D-08).

Provenance of every shape in this file
--------------------------------------
Transcribed from developers.tiktok.com on 2026-08-24 and recorded in
`.planning/spikes/002-tiktok-round-trip/README.md`, which is the source this
file copies from. Tagged per CLAUDE.md's evidence discipline:

  `[V]` Creator info    POST /v2/post/publish/creator_info/query/ -- MANDATORY
                        before a direct post, per the UX guidelines.
  `[V]` Init            POST /v2/post/publish/video/init/, scope `video.publish`
  `[V]` Status          POST /v2/post/publish/status/fetch/, field `publish_id`
  `[V]` post_info keys  privacy_level, title, disable_duet, disable_stitch,
                        disable_comment, video_cover_timestamp_ms,
                        brand_content_toggle, brand_organic_toggle, is_aigc
  `[V]` privacy_level   PUBLIC_TO_EVERYONE, MUTUAL_FOLLOW_FRIENDS,
                        FOLLOWER_OF_CREATOR, SELF_ONLY
  `[V]` source_info     FILE_UPLOAD: source, video_size, chunk_size,
                        total_chunk_count / PULL_FROM_URL: source, video_url
  `[V]` Unaudited apps  "All content posted by unaudited clients will be
                        restricted to private viewing mode."

What is NOT transcribed, and is therefore NOT invented here
-----------------------------------------------------------
The full response BODY of `creator_info/query/` (the real one carries the
creator's avatar/nickname and per-account toggles) and the exact shape of
TikTok's error object were not transcribed by SPIKE-002 -- the spike needed the
OAuth half, and half B never ran. Every field below whose value could not be
copied is marked `PLACEHOLDER` inline. This is the point of D-08: a fake that
fabricates `{"error": {"code": ..., "log_id": ...}}` from memory would hand
Phase 2 a shape to code against that nobody has ever seen a server emit, and the
mismatch would surface as a live-integration bug rather than a test failure.

`is_aigc` is included and defaulted to True because REQ-002 requires the AI
disclosure flag on every post, and SPIKE-002 pinned this as the field name `[V]`.

Adapter triple (D-11)
---------------------
`get_tiktok_publisher` accepts `api`, `bridge` and `browser`. All three still
return the same fake -- Phase 1 ships no live adapter at all -- but the choice
itself is no longer open: **D-29 (2026-08-25) selected `bridge`.**

The reasoning, since the alternatives are not deleted: an unaudited client cannot
post publicly regardless of account tier `[V]`, so `api` costs a 3-6 week audit
wait before anything can post. `browser` avoids that but collapses the Brief SA2
identity isolation REQ-013 protects, by putting the revenue account behind an
automatable browser session. `bridge` publishes through a provider's already
audited app: public posting immediately, and REQ-013 stands unamended.

`api` remains the endgame once REQ-032's audit clears, and D-10's port contract
makes that swap a transport change. The label is recorded on the instance so a
test can assert the selection reached the adapter, and so the branch to add is
obvious and singular.
"""

from __future__ import annotations

from typing import Any

from connectors.fakes.base import FakeAdapterBase
from connectors.ports import FailMode, PlatformError

__all__ = [
    "ADAPTERS",
    "POST_INFO_FIELDS",
    "PRIVACY_LEVELS",
    "SOURCE_INFO_FIELDS",
    "FakeTikTokPublisher",
    "get_tiktok_publisher",
]

# `[V]` transcribed, SPIKE-002 README "Content Posting" table.
PRIVACY_LEVELS = (
    "PUBLIC_TO_EVERYONE",
    "MUTUAL_FOLLOW_FRIENDS",
    "FOLLOWER_OF_CREATOR",
    "SELF_ONLY",
)

POST_INFO_FIELDS = (
    "privacy_level",
    "title",
    "disable_duet",
    "disable_stitch",
    "disable_comment",
    "video_cover_timestamp_ms",
    "brand_content_toggle",
    "brand_organic_toggle",
    "is_aigc",
)

SOURCE_INFO_FIELDS = {
    "FILE_UPLOAD": ("source", "video_size", "chunk_size", "total_chunk_count"),
    "PULL_FROM_URL": ("source", "video_url"),
}

# D-11. Three possible adapters, none committed in Phase 1.
ADAPTERS = ("api", "bridge", "browser")


class FakeTikTokPublisher(FakeAdapterBase):
    """A PublisherPort implementation with no transport behind it."""

    # The CODE is now `[V]`; the ENVELOPE around it is still PLACEHOLDER.
    #
    # This carried `invalid_params` (plural) until plan 02-04, sourced from an
    # unspecified "RESEARCH §8" and flagged in this docstring as a placeholder.
    # TikTok's own reference returns `invalid_param` -- SINGULAR
    # `[V] developers.tiktok.com/doc/content-posting-api-reference-direct-post,
    # fetched 2026-08-27; 02-RESEARCH Common Pitfalls #4]`. Corrected rather than
    # left standing: a placeholder that is one character away from the real value
    # is the worst kind, because a caller who pattern-matches on it will look
    # right in review and fail on the wire.
    #
    # SPIKE-002 transcribed the OAuth error string style (`invalid_grant: ...`)
    # but not the Content Posting API's error OBJECT, so there is still no
    # `log_id` here and no invented status.
    error_payload = {"error": {"code": "invalid_param"}}
    error_status = None

    def __init__(
        self,
        fail_mode: FailMode = "none",
        adapter: str = "api",
        require_creator_info: bool = True,
    ) -> None:
        super().__init__(fail_mode)
        self.adapter = adapter
        self.require_creator_info = require_creator_info
        self.creator_info_queried = False

    # -- mandatory pre-publish step -----------------------------------------

    def creator_info(self) -> dict:
        """
        `POST /v2/post/publish/creator_info/query/` `[V]`

        Mandatory before a direct post. The fake enforces that ordering rather
        than merely offering the method, because "mandatory" that nothing checks
        is a comment, and the whole reason for a contract-grounded fake is to
        make the platform's rules fail in a test instead of in an audit.
        """
        self._record("creator_info")
        self._fail_if_configured()

        # A response body counts as received whether or not it was complete --
        # the partial-write case is a 200. Setting the flag here, after the
        # raising modes, models exactly that.
        self.creator_info_queried = True

        if self._partial:
            return {"data": {}}

        return {
            "data": {
                # `[V]` -- the enum is transcribed. Which subset a given creator
                # is offered is per-account; the fake offers all four.
                "privacy_level_options": list(PRIVACY_LEVELS),
                # PLACEHOLDER: the real body carries creator_avatar_url,
                # creator_username, creator_nickname, comment_disabled,
                # duet_disabled, stitch_disabled and
                # max_video_post_duration_sec. None of those were transcribed by
                # SPIKE-002, so their values here are not claimed to match the
                # live API and Phase 2 must re-transcribe before depending on
                # them.
                "creator_username": "placeholder-until-spike-002-half-b",
            },
            # PLACEHOLDER: TikTok returns an `error` object even on success
            # (code "ok"); the exact shape is untranscribed.
        }

    # -- the publish itself --------------------------------------------------

    def build_post_info(
        self, title: str, privacy_level: str = "SELF_ONLY", **overrides: Any
    ) -> dict:
        """
        The `post_info` object, with every transcribed key present `[V]`.

        Defaults chosen for safety rather than convenience: SELF_ONLY because an
        unaudited client's posts are restricted to private viewing anyway `[V]`
        and a fake that defaults to PUBLIC_TO_EVERYONE would let a caller
        develop against a privacy level it cannot actually use; `is_aigc=True`
        because REQ-002 requires the disclosure on every post and a default of
        False would make the invariant something a caller has to remember.
        """
        if privacy_level not in PRIVACY_LEVELS:
            raise PlatformError(
                f"invalid privacy_level {privacy_level!r}",
                payload={"error": {"code": "invalid_param"}},
            )
        if "is_aigc" in overrides and overrides["is_aigc"] is not True:
            # REQ-002 is an invariant, not a default. Defaulting it to True and
            # then letting `**overrides` quietly unset it would have made the
            # disclosure exactly what the paragraph above says it must not be:
            # something a caller has to remember. Refused rather than ignored,
            # so a caller who believes they are turning it off finds out.
            raise PlatformError(
                "is_aigc cannot be disabled -- REQ-002 requires the AI-disclosure "
                "flag on every published item, and non-disclosure is the only "
                "documented distribution penalty this platform applies [V]",
                payload={"error": {"code": "invalid_param"}},
            )
        post_info = {
            "privacy_level": privacy_level,
            "title": title,
            "disable_duet": False,
            "disable_stitch": False,
            "disable_comment": False,
            "video_cover_timestamp_ms": 1000,
            "brand_content_toggle": False,
            "brand_organic_toggle": False,
            "is_aigc": True,
        }
        post_info.update(overrides)
        return post_info

    def publish(
        self,
        content_item_id: int,
        channel_id: int,
        asset_path: str,
        post_info: dict,
    ) -> dict:
        """
        `POST /v2/post/publish/video/init/` `[V]`, returning `data.publish_id`.

        `post_info` is required by the port (REQ-002) and re-checked HERE rather
        than trusted from `build_post_info`. The helper is the convenient path,
        not the only one: a caller may assemble the dict itself, and the check
        that matters belongs at the boundary the live adapter will also cross.

        The response shape is the one RESEARCH §8 specifies and the spike's
        status endpoint keys off: `{"data": {"publish_id": ...}}`. Under
        `partial_write` the same 200-shaped body comes back with `publish_id`
        null -- a caller that writes `publications.platform_post_id` from it
        without checking has just recorded a post that does not exist
        (threat T-01-13).
        """
        self._record(
            "publish",
            content_item_id=content_item_id,
            channel_id=channel_id,
            asset_path=asset_path,
            post_info=post_info,
        )
        if post_info.get("is_aigc") is not True:
            raise PlatformError(
                "post_info.is_aigc must be True -- REQ-002 requires the "
                "AI-disclosure flag on every published item",
                payload={"error": {"code": "invalid_param"}},
            )
        self._fail_if_configured()

        if self.require_creator_info and not self.creator_info_queried:
            raise PlatformError(
                "creator_info/query must be called before a direct post",
                payload={"error": {"code": "invalid_param"}},
            )

        if self._partial:
            return {"data": {"publish_id": None}}

        return {"data": {"publish_id": f"fake-{content_item_id}-{channel_id}"}}

    def status(self, publish_id: str) -> dict:
        """
        `POST /v2/post/publish/status/fetch/`, keyed on `publish_id` `[V]`.

        PLACEHOLDER: the status vocabulary itself was not transcribed. The value
        below is a stand-in and Phase 2 must re-transcribe before branching on
        it.
        """
        self._record("status", publish_id=publish_id)
        self._fail_if_configured()
        if self._partial:
            return {"data": {"publish_id": publish_id, "status": None}}
        return {"data": {"publish_id": publish_id, "status": "PLACEHOLDER_PUBLISHED"}}


def get_tiktok_publisher(
    adapter: str = "api", fail_mode: FailMode = "none"
) -> FakeTikTokPublisher:
    """
    Select a TikTok publishing adapter by label (D-11).

    All three labels return a fake today. That is not a stub standing in for
    three future branches this function will grow -- it is the honest state of a
    decision that is explicitly open, and returning the same fake for all three
    keeps every caller written against the port rather than against whichever
    adapter happens to win.

    An unknown label raises rather than defaulting to `api`. A silent default
    here would let a typo in a config file pick a transport nobody intended,
    which for `browser` versus `api` is a difference with REQ-013 identity
    consequences, not a typo with a shrug.
    """
    if adapter not in ADAPTERS:
        raise ValueError(f"unknown TikTok adapter {adapter!r}; expected one of {ADAPTERS}")
    return FakeTikTokPublisher(fail_mode=fail_mode, adapter=adapter)
