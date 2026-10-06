"""
The Zernio bridge publisher fake (D-08, D-30, D-31).

Provenance of every shape in this file
--------------------------------------
Transcribed from docs.zernio.com on 2026-08-27 and recorded in
`.planning/phases/02-publish-path/02-RESEARCH.md` "Code Examples", which is the
source this file copies from. Tagged per CLAUDE.md's evidence discipline:

  `[CITED]` Instagram  `isAiGenerated` -- documented as covering "feed posts,
                       Reels, Stories, and carousels", so Instagram can apply
                       its AI-generated label. Also `contentType`, `shareToFeed`,
                       `firstComment` and the FLAT `mediaItems` array.
  `[CITED]` TikTok     `video_made_with_ai` -- the disclosure flag. Documented
                       as OPTIONAL by Zernio; REQ-002 makes it mandatory here.
                       Its applicability to PHOTO posts is UNCONFIRMED (CONTEXT
                       Must Verify #2) and is not asserted anywhere below.
  `[CITED]` TikTok     `content_preview_confirmed` / `express_consent_given` are
                       documented REQUIRED legal confirmations -- TikTok's rule,
                       not our policy.
  `[CITED]` TikTok     `GET /accounts/{accountId}/tiktok/creator-info` returning
                       `privacyLevels`, `postingLimits`, `commercialContentTypes`.
                       This endpoint is why Zernio was selected and Ayrshare was
                       disqualified (D-30) -- it is the one thing a bridge cannot
                       be without and still satisfy `PublisherPort.creator_info`.
  `[CITED]` Analytics  `GET /analytics/get-analytics?postId=` and its field list;
                       HTTP 202 = sync pending, HTTP 424 = all platforms failed.
  `[M]`     Pricing / the audited-client claim. Vendor pages. Never repeated as
            fact anywhere in this file, and the D-32 probe is what would settle
            the second one.

What is NOT transcribed, and is therefore NOT invented here
-----------------------------------------------------------
Zernio's publish RESPONSE envelope and its ERROR envelope were not found in the
docs fetched 2026-08-27 (RESEARCH Open Question 7). Every field below whose
value could not be copied says PLACEHOLDER inline AND in the returned payload,
and `error_status` is None rather than a plausible-looking 400 -- a fake that
fabricates a status nobody has observed a server emit hands Phase 2 a shape to
code against that does not exist, and the mismatch then surfaces as a live
integration bug instead of a test failure. That is precisely what D-08 forbids.
Plan 02-07's first live call grounds the envelopes.

Zernio's FACEBOOK field list was likewise not found. `FACEBOOK_FIELDS` below is
therefore NOT a transcription: it is what our own builder emits plus Meta's `[V]`
`provenance_info`, and it is marked as such. The consequence is deliberate: this
fake does not refuse an unrecognised Facebook key, because refusing one would
assert a completeness nobody has observed. Absence of a transcription is recorded
as absence, not filled in.

Field-vocabulary validation, and its deliberate limits
-------------------------------------------------------
`publish()` re-checks three things at the boundary rather than trusting that
`connectors/payload_builders.py` ran:

  1. **Foreign-TRACK fields.** `is_aigc`, `disable_duet`, `title` and friends are
     TikTok's DIRECT-API names `[V, SPIKE-002]`. On the Zernio track the
     equivalent is `video_made_with_ai`. Mixing them is the specific hazard
     02-PATTERNS names -- and it is the dangerous kind, because a payload
     carrying `is_aigc: True` LOOKS disclosed to a human reader while carrying no
     field Zernio will forward. Meta's nested `children` carousel wrapper is
     refused for the same reason: it is the Graph API's shape, and anyone
     arriving from Meta's docs will reach for it.
  2. **The wrong platform's disclosure field.** `isAiGenerated` on a TikTok
     payload discloses nothing. Same failure, different spelling.
  3. **Per-platform required fields** -- TikTok's privacy enum and its two legal
     confirmations, Facebook's mandatory media, and the flat-array shape of
     `mediaItems`.

What it deliberately does NOT do is refuse every key absent from the cited
vocabularies. `ops/submit.build_post_info` sends `caption`, whose Zernio field
name is explicitly UNCONFIRMED -- a completeness check would refuse it, and the
correct response to "we do not know the caption field's name" is to record that
we do not know, not to encode a guess in an assertion.

The recorded absence, faked faithfully
--------------------------------------
`creator_info()` RAISES `AccountStatusUnavailable` for an Instagram or Facebook
instance. That is not a stub and not laziness: Zernio documents no
account-status endpoint for either platform, and COVERAGE.md records both as
OPT-OUT *recorded absences*. A fake that returned a plausible Instagram
creator-info body would be inventing an endpoint, and -- worse -- the
orchestrator's graceful-skip path would then never be exercised by any test,
so the one code path that keeps Instagram publishable would be unproven.

For TikTok the endpoint exists and is MANDATORY before a direct post `[V]`
(SPIKE-002), so this fake enforces the ordering: `publish()` on a TikTok instance
refuses if `creator_info()` was never called. "Mandatory" that nothing checks is
a comment.

One instance per (channel, account)
-----------------------------------
`account_id` is a CONSTRUCTOR argument, closed over per instance, because
`PublisherPort.creator_info()` takes zero parameters and D-31 needs one adapter
class serving many accounts (RESEARCH Pattern 2). Widening the Protocol to carry
an account id would ripple into every fake, every test and Phase 5's tool
wrapper; constructing per-account instances costs nothing and keeps the port
untouched. The Zernio `accountId` is NOT a secret -- it lives in
`accounts.credential_ref` (RESEARCH Pattern 3); only the one shared API key goes
in the machine-scoped store.

The account id is echoed in `creator_info()`'s body for a reason worth stating:
it is what lets a test prove two instances are genuinely account-scoped rather
than sharing state. RESEARCH Pitfall 2 names a shared singleton as the warning
sign, and a fake that returned an identical body regardless of `account_id`
would make the bug it warns about invisible.
"""

from __future__ import annotations

from typing import Any

from connectors.fakes.base import FakeAdapterBase
from connectors.ports import (
    AccountStatusUnavailable,
    AnalyticsEndpointGone,
    AnalyticsResult,
    FailMode,
    PlatformError,
    PostUnreadable,
    RateLimit,
)

__all__ = [
    "ANALYTICS_ENDPOINT_GONE_PAYLOAD",
    "ANALYTICS_FIELDS",
    "DISCLOSURE_FIELDS",
    "FACEBOOK_FIELDS",
    "FOREIGN_TRACK_FIELDS",
    "INSTAGRAM_ANALYTICS_FIELDS",
    "INSTAGRAM_FIELDS",
    "NO_ACCOUNT_STATUS_ENDPOINT",
    "PLATFORMS",
    "POST_UNREADABLE_PAYLOAD_PLACEHOLDER",
    "PRIVACY_LEVELS",
    "TIKTOK_FIELDS",
    "TIKTOK_LEGAL_FIELDS",
    "FakeZernioPublisher",
]

# Platforms one Zernio adapter carries (D-31). Lowercase, matching the
# `channels.platform` convention already established by `tests/test_outbox.py`.
PLATFORMS = ("instagram", "facebook", "tiktok")

#: Filler for the fields of the real PostCreateResponse we do not model.
#:
#: These two are SHAPE, not data: their presence and type are what production
#: sends, and no caller reads them. They are deliberately obvious as fakes —
#: a plausible-looking ObjectId here would be a value someone might one day
#: mistake for an observation.
FAKE_USER_ID = "fake-user-000000000000000000"
FAKE_CREATED_AT = "2026-01-01T00:00:00.000Z"

#: Platform -> the field in `post_info` carrying the AI-disclosure flag.
#:
#: This is a SECOND copy of the mapping `publish/guard.py` holds, and the
#: duplication is deliberate rather than an oversight. `fake_tiktok.py` sets the
#: precedent and states the reason: `publish()` re-checks the flag at the
#: boundary rather than trusting that a guard ran, "which is where the check has
#: to be if it is to mean anything for an adapter that was written without
#: reading the helper". The live adapter (`connectors/zernio_client.py`) crosses
#: this same boundary. Drift between the copies is caught by a test that compares
#: them (`tests/test_publish_idempotency.py`), so the defence-in-depth is bought
#: without the usual cost of duplication.
#:
#: `facebook` was `None` until plan 02-03, recording that no disclosure field
#: was confirmed for Facebook at all. That finding is WITHDRAWN, not softened: it
#: had been checked against Zernio's docs and Meta's policy pages, and a direct
#: read of Meta's Graph API reference (Page `/photos` edge, 2026-08-27, read
#: twice) found `provenance_info` with required `is_gen_ai` / `provenance_type`
#: sub-fields `[V]`.
#:
#: The path is DOTTED, and a flat `post_info.get(field)` check would read `None`
#: for a correctly disclosed Facebook payload -- so this fake resolves the path,
#: exactly as `publish/guard.py` does. Whether ZERNIO forwards the field is a
#: separate, still-unobserved question `[M]`; that one is answered by an
#: `ai_disclosure` capability probe, not by this boundary check.
DISCLOSURE_FIELDS: dict[str, str | None] = {
    "instagram": "isAiGenerated",  # [CITED] docs.zernio.com/platforms/instagram
    "facebook": "provenance_info.is_gen_ai",  # [V] developers.facebook.com /photos
    "tiktok": "video_made_with_ai",  # [CITED] docs.zernio.com/platforms/tiktok
}

#: `[V]` TikTok's privacy enum. Independently transcribed here rather than
#: imported from `connectors/payload_builders.py`, for the same reason
#: `publish/guard.py` keeps its own copy: a boundary check that imports its
#: vocabulary from the layer it is checking agrees with that layer even when the
#: layer is wrong. `tests/test_fake_zernio.py` compares the copies.
PRIVACY_LEVELS = (
    "PUBLIC_TO_EVERYONE",
    "MUTUAL_FOLLOW_FRIENDS",
    "FOLLOWER_OF_CREATOR",
    "SELF_ONLY",
)

#: `[CITED]` docs.zernio.com/platforms/tiktok, fetched 2026-08-27. The Zernio
#: TikTok settings vocabulary -- NOT TikTok's own direct-API `post_info` names,
#: which are a different track (see FOREIGN_TRACK_FIELDS).
TIKTOK_FIELDS = (
    "privacy_level",
    "allow_comment",
    "allow_duet",
    "allow_stitch",
    "video_made_with_ai",
    "media_type",
    "photo_cover_index",
    "draft",
    "commercialContentType",
    "content_preview_confirmed",
    "express_consent_given",
)

#: `[CITED]` Documented as REQUIRED legal confirmations by TikTok -- their rule,
#: not our policy. A payload missing either is one the platform is entitled to
#: reject and that we would have no defence for having sent, so the fake refuses
#: it at the boundary rather than letting a caller who skipped the builder
#: discover it live.
TIKTOK_LEGAL_FIELDS = ("content_preview_confirmed", "express_consent_given")

#: `[CITED]` docs.zernio.com/platforms/instagram, fetched 2026-08-27.
INSTAGRAM_FIELDS = (
    "contentType",
    "shareToFeed",
    "isAiGenerated",
    "firstComment",
    "mediaItems",
)

#: NOT A TRANSCRIPTION -- PLACEHOLDER completeness. Zernio's Facebook field list
#: was not found in the docs fetched 2026-08-27. These two are what
#: `connectors/payload_builders.build_facebook_post_info` emits: `mediaItems`
#: (COVERAGE.md's `facebook.photo-post` row) and Meta's `provenance_info` `[V]`.
#: Listed for documentation and for the required-field check below; deliberately
#: NOT used to refuse unrecognised keys, because the list is not known to be
#: complete and refusing on an unknown-completeness list asserts an absence
#: nobody observed.
FACEBOOK_FIELDS = ("mediaItems", "provenance_info")

#: `[V]` TikTok's DIRECT-API `post_info` names (SPIKE-002 transcription, mirrored
#: in `connectors/fakes/fake_tiktok.POST_INFO_FIELDS`) plus Meta's nested
#: carousel wrapper. None of these belongs on a Zernio payload, on any platform.
#:
#: This check earns its place because the failure is silent in the worst way:
#: `is_aigc: True` reads to a human as "disclosure is set", while Zernio would
#: forward no disclosure field at all -- a REQ-002 violation that passes review.
FOREIGN_TRACK_FIELDS = {
    "is_aigc": "TikTok direct-API disclosure flag; the Zernio field is 'video_made_with_ai'",
    "disable_comment": "TikTok direct-API; the Zernio field is 'allow_comment' (inverted)",
    "disable_duet": "TikTok direct-API; the Zernio field is 'allow_duet' (inverted)",
    "disable_stitch": "TikTok direct-API; the Zernio field is 'allow_stitch' (inverted)",
    "video_cover_timestamp_ms": "TikTok direct-API only",
    "brand_content_toggle": "TikTok direct-API; the Zernio field is 'commercialContentType'",
    "brand_organic_toggle": "TikTok direct-API; the Zernio field is 'commercialContentType'",
    "children": "Meta Graph API's nested carousel wrapper; Zernio's shape is a FLAT 'mediaItems' array",
}

#: `[CITED]` docs.zernio.com/analytics/get-analytics -- returned for every
#: platform. Stored VERBATIM and platform-prefixed by plan 02-05's collector
#: (D-44): normalizing on write would discard the observation, and if one
#: platform's "views" later turns out to count something different from
#: another's, every historical row would already have asserted they were equal.
ANALYTICS_FIELDS = (
    "impressions",
    "reach",
    "likes",
    "comments",
    "shares",
    "saves",
    "clicks",
    "views",
    "engagementRate",
    "lastUpdated",
)

#: `[CITED]` Instagram-exclusive extras from the same endpoint.
INSTAGRAM_ANALYTICS_FIELDS = (
    "follows",
    "reposts",
    "reels_skip_rate",
    "ig_reels_avg_watch_time",
    "ig_reels_video_view_total_time",
)

# Platforms for which Zernio documents NO account-status endpoint. COVERAGE.md
# records these as OPT-OUT recorded absences, not as untested choices.
NO_ACCOUNT_STATUS_ENDPOINT = ("instagram", "facebook")

#: `[V] OBSERVED live 2026-08-31]` -- what Zernio answers when it does not ROUTE
#: the request. This one is GROUNDED, and it is the reason the analytics path was
#: corrected: `/analytics/get-analytics` was tagged `[CITED]`, transcribed from a
#: docs page of that name, and the live API returned exactly this (WINDOWS #18).
#:
#: The `error` STRING is verbatim. The `details.openapi` VALUE is not -- WINDOWS
#: #16 records only that the envelope carried a link there, which is how the API
#: index was reached -- so the value below says PLACEHOLDER and nothing reads it.
#: The key is present because its presence was observed; its content was not.
ANALYTICS_ENDPOINT_GONE_PAYLOAD = {
    "error": "No such API endpoint: GET /analytics/get-analytics",
    "details": {"openapi": "PLACEHOLDER"},
}

#: PLACEHOLDER, and the label is the whole point (WINDOWS #4).
#:
#: Zernio's response to an analytics read whose `postId` names a post that no
#: longer exists has NEVER been observed -- not in the docs fetched 2026-08-27,
#: not in `zernio.com/openapi.json` v1.0.4, not in plan 02-07's live session,
#: which created and deleted a draft but never asked about a deleted one.
#:
#: So this body is INVENTED and says so in its own value. Compare
#: `ANALYTICS_ENDPOINT_GONE_PAYLOAD` above, which is a transcription and carries
#: no marker. WINDOWS #4 is why the two are distinguishable at a glance: the
#: publish envelope was an invented `{"data": {"postId": ...}}` wrapper, honestly
#: labelled PLACEHOLDER, and it is why the 2026-08-31 defect survived 838 green
#: tests -- every test exercised a shape production never sent.
#:
#: What a test built on this MAY assert: that the collector reaches its terminal
#: path when the client raises `PostUnreadable`. What it may NOT assert: that any
#: particular body causes that. The BODY is fiction; the classification rule
#: lives in `connectors/zernio_client.py::_raise_for_404` and is tested against
#: the shapes that were actually observed.
POST_UNREADABLE_PAYLOAD_PLACEHOLDER = {
    "error": "PLACEHOLDER_zernio_post_not_found",
    "_shape": "PLACEHOLDER",
}


def _disclosed(post_info: Any, path: str) -> bool:
    """
    Resolve a dotted disclosure path, requiring the leaf to be literally `True`.

    An independent copy of `publish.guard._disclosed`, and independent on
    purpose: this is the boundary re-check that survives a caller who never ran
    the guard (the `fake_tiktok.py` precedent). Importing the guard's version
    would make the fake's check pass whenever the guard's does, including when
    the guard is wrong -- which is the one case the duplication exists to catch.
    """
    node: Any = post_info
    for part in path.split("."):
        if not isinstance(node, dict):
            return False
        node = node.get(part)
    return node is True


class FakeZernioPublisher(FakeAdapterBase):
    """A PublisherPort implementation over the Zernio bridge, with no transport."""

    # PLACEHOLDER: Zernio's error envelope was not found in the docs fetched
    # 2026-08-27 (RESEARCH Open Question 7). The key is named so a reader cannot
    # mistake it for a transcribed code, and `error_status` stays None rather
    # than inventing a status nobody has observed.
    error_payload = {"error": {"code": "PLACEHOLDER_zernio_error_code"}}
    error_status = None

    def __init__(
        self,
        fail_mode: FailMode = "none",
        platform: str = "instagram",
        account_id: str = "fake-acct",
        landed_despite_failure: bool = False,
        analytics_pending: bool = False,
        analytics_all_failed: bool = False,
        analytics_post_unreadable: bool = False,
        analytics_endpoint_gone: bool = False,
        reject_first_comment: bool = False,
    ) -> None:
        """
        `landed_despite_failure` models the one case the outbox exists for.

        A timeout is a request the platform may well have PROCESSED -- the whole
        reason `begin_intent` commits before the side effect. A fake in which a
        raising fail_mode never lands models a world where failures have no side
        effects, which is the false assumption that makes every idempotency test
        decorative. With this set, `publish()` records the post as landed and
        THEN raises, so a test can prove the retry probes, finds it, and does not
        double-post. Default False: the common case (a 4xx rejection) genuinely
        did not land, and a fake that always claimed otherwise would be the same
        lie in the other direction.

        `analytics_pending` and `analytics_all_failed` are the analytics
        endpoint's two documented non-happy outcomes -- HTTP 202 and HTTP 424
        `[CITED]`. They are SEPARATE knobs rather than new `FailMode` values, and
        that is not a workaround: `FailMode` is a four-mode vocabulary shared by
        every fake and derived from the `FailMode` Literal itself, so adding a
        Zernio-specific mode to it would make three unrelated fakes owe an
        implementation of a state their platforms do not have. These are one
        endpoint's contract, so they live on the fake that has that endpoint.

        `analytics_post_unreadable` and `analytics_endpoint_gone` are the two
        HTTP 404s `connectors/zernio_client.py::_raise_for_404` now tells apart,
        and they are separate knobs for the same reason -- plus a sharper one:
        they are not two severities of one thing, they are two DIFFERENT things
        that happen to share a status code. A single `analytics_404` knob would
        reproduce inside the fake the exact collapse the client was just fixed
        to stop making.

          `analytics_post_unreadable` -- Zernio's application layer refused ONE
              postId. Raises `PostUnreadable`, whose docstring is explicit that
              the cause (deleted / wrong id / provider fault) is UNVERIFIED. Its
              payload is `POST_UNREADABLE_PAYLOAD_PLACEHOLDER`, INVENTED and
              labelled so: no such response has ever been observed.
          `analytics_endpoint_gone` -- the router answered. Raises
              `AnalyticsEndpointGone` carrying the payload that WAS observed on
              2026-08-31. It is about the transport, so a caller must stop the
              whole cycle rather than blame the post it happened to be holding.

        Neither is a `FailMode` and neither is `analytics_all_failed`: a 424
        means every platform's SYNC failed for a post that exists, which is a
        third state again, and the fake is only useful if it keeps all three
        distinguishable.
        """
        super().__init__(fail_mode)
        if platform not in PLATFORMS:
            # Loud, for the same reason `fail_mode` is: a typo'd platform would
            # otherwise silently produce a fake whose disclosure check keys off a
            # field name that is never present, so every publish would "correctly"
            # refuse and the test asserting a successful publish would look like
            # a code bug.
            raise ValueError(f"unknown platform {platform!r}; expected one of {PLATFORMS}")
        self.platform = platform
        self.account_id = account_id
        self.landed_despite_failure = landed_despite_failure
        self.analytics_pending = analytics_pending
        self.analytics_all_failed = analytics_all_failed
        self.analytics_post_unreadable = analytics_post_unreadable
        self.analytics_endpoint_gone = analytics_endpoint_gone
        #: Models a bridge that refuses a payload carrying `firstComment`.
        #: The field is [CITED] for Instagram and UNOBSERVED live on either
        #: platform (D-71), so the publish path treats its rejection as SOFT:
        #: the orchestrator retries once with the field stripped and records
        #: `publish.first_comment_not_placed`. This knob is what makes that
        #: path testable; the 400 status is asserted because a validation
        #: refusal IS a 4xx by HTTP semantics, while the BODY stays the
        #: placeholder envelope -- no real rejection body has been observed,
        #: and inventing one would be D-08's fabricated evidence.
        self.reject_first_comment = reject_first_comment
        #: Set by `creator_info()` on a TikTok instance, AFTER the raising modes.
        #: `publish()` refuses without it -- TikTok documents the query as a
        #: mandatory pre-publish step `[V]`.
        self.creator_info_queried = False
        #: (content_item_id, channel_id) -> platform post id, for posts this
        #: fake actually accepted. This is what the platform HOLDS, which is a
        #: different question from what was CALLED (`self.calls`) -- and the
        #: distinction is the entire point of the recovery probe.
        self.published: dict[tuple[int, int], str] = {}

    # -- pre-publish account status ------------------------------------------

    def creator_info(self) -> dict:
        """
        `GET /accounts/{accountId}/tiktok/creator-info` `[CITED]` -- for TikTok.

        For Instagram and Facebook this RAISES `AccountStatusUnavailable`,
        because Zernio documents no equivalent endpoint for either. See the
        module docstring: faking a body here would invent an endpoint and would
        leave the orchestrator's graceful-skip path untested.
        """
        self._record("creator_info", platform=self.platform, account_id=self.account_id)

        # The recorded absence comes BEFORE `_fail_if_configured`, and the
        # ordering is the faithful one rather than the tidy one: there is no
        # endpoint here, so no request is made, so no transport failure is
        # possible. A fake that let `fail_mode="timeout"` raise here would model
        # a request timing out against a URL that does not exist -- and it would
        # also mean a fail-mode instance could never reach `publish` through the
        # orchestrator, quietly making the publish-path failure tests untestable.
        if self.platform in NO_ACCOUNT_STATUS_ENDPOINT:
            raise AccountStatusUnavailable(
                f"Zernio documents no account-status endpoint for "
                f"{self.platform!r} (recorded absence, COVERAGE.md). This is not "
                f"a failure -- the caller logs the skip and proceeds.",
                payload={},
            )

        # TikTok's endpoint DOES exist, so it can fail like any other call.
        self._fail_if_configured()

        # AFTER the raising modes, mirroring `fake_tiktok.py`: a body counts as
        # received whether or not it was complete, and `partial_write` IS a 200.
        self.creator_info_queried = True

        if self._partial:
            return {"data": {}}

        return {
            "data": {
                # `[CITED]` -- the three field names Zernio's TikTok creator-info
                # endpoint is documented to return.
                "privacyLevels": list(PRIVACY_LEVELS),
                # PLACEHOLDER: the SHAPE of postingLimits and
                # commercialContentTypes was not transcribed -- only that the
                # fields exist. Values below are stand-ins; nothing may branch on
                # them until plan 02-07 transcribes a live response.
                "postingLimits": "PLACEHOLDER",
                "commercialContentTypes": "PLACEHOLDER",
                # Echoed so a test can prove two instances are account-scoped
                # rather than sharing state (RESEARCH Pitfall 2's warning sign).
                "accountId": self.account_id,
            },
            "_shape": "PLACEHOLDER",
        }

    # -- payload discipline, re-checked at the boundary ----------------------

    def _refuse(self, message: str) -> PlatformError:
        return PlatformError(message, payload=self.error_payload)

    def _check_vocabulary(self, post_info: Any) -> None:
        """
        Per-platform field discipline. See the module docstring for the limits.

        Not a completeness check. This refuses fields that are known to belong
        somewhere else, and requires fields the platform documents as required.
        It does not refuse a field merely because our transcription does not
        mention it -- `ops/submit.build_post_info` sends `caption`, whose Zernio
        name is explicitly UNCONFIRMED, and refusing it would be encoding a guess
        as an assertion.
        """
        if not isinstance(post_info, dict):
            raise self._refuse(
                f"post_info must be a dict, got {type(post_info).__name__}"
            )

        for key, why in FOREIGN_TRACK_FIELDS.items():
            if key in post_info:
                raise self._refuse(
                    f"{key!r} does not belong on a Zernio payload: {why}. "
                    f"Mixing the direct-API vocabulary into the bridge track is "
                    f"the specific hazard 02-PATTERNS names -- and the dangerous "
                    f"kind, because such a payload reads as correct while "
                    f"carrying no field the bridge forwards."
                )

        for other, field in DISCLOSURE_FIELDS.items():
            if other == self.platform or not field or "." in field:
                continue
            if field in post_info:
                raise self._refuse(
                    f"{field!r} is {other}'s AI-disclosure field, not "
                    f"{self.platform}'s. A payload disclosing under the wrong "
                    f"platform's key discloses nothing (REQ-002)."
                )

        if self.platform == "tiktok":
            self._check_tiktok(post_info)
        elif self.platform == "instagram":
            self._check_media_items(post_info.get("mediaItems"), required=False)
        elif self.platform == "facebook":
            self._check_media_items(post_info.get("mediaItems"), required=True)

    def _check_tiktok(self, post_info: dict) -> None:
        level = post_info.get("privacy_level")
        if level is None:
            raise self._refuse(
                "TikTok post_info carries no 'privacy_level'. It is never "
                "defaulted -- REQ-032 caps visibility at SELF_ONLY until D-32's "
                "probe passes, and a payload naming no level lets TikTok decide."
            )
        if level not in PRIVACY_LEVELS:
            raise self._refuse(
                f"invalid privacy_level {level!r}; expected one of "
                f"{PRIVACY_LEVELS} [V, developers.tiktok.com via SPIKE-002]"
            )
        for legal_field in TIKTOK_LEGAL_FIELDS:
            if post_info.get(legal_field) is not True:
                raise self._refuse(
                    f"TikTok post_info.{legal_field} must be True -- documented "
                    f"as a REQUIRED legal confirmation "
                    f"[CITED docs.zernio.com/platforms/tiktok 2026-08-27]. This "
                    f"is TikTok's rule, not our policy."
                )

    def _check_media_items(self, media_items: Any, *, required: bool) -> None:
        """
        `mediaItems` is a FLAT array of `{type, url}` dicts `[CITED]`.

        `required=True` for Facebook: a Facebook post with no media is text-only
        or link-only, and both are what REQ-029 forbids -- so "empty media" is
        the same requirement approached from the other side, not a validation
        nicety. Instagram's single-media shape was not transcribed, so absence is
        permitted there rather than assumed illegal.
        """
        if media_items is None:
            if required:
                raise self._refuse(
                    "REQ-029: a Facebook payload with no 'mediaItems' is "
                    "text-only or link-only. Facebook is a redistribution "
                    "channel for native media; 'never a link post' is a locked "
                    "project decision."
                )
            return
        if isinstance(media_items, dict) or not isinstance(media_items, (list, tuple)):
            raise self._refuse(
                f"mediaItems must be a FLAT list of {{'type','url'}} dicts, got "
                f"{type(media_items).__name__}. The nested wrapper belongs to "
                f"Meta's own Graph API, not to the bridge [CITED]."
            )
        if required and not media_items:
            raise self._refuse(
                "REQ-029: a Facebook payload with an EMPTY 'mediaItems' is the "
                "same text-or-link post as one with none at all."
            )
        for index, item in enumerate(media_items):
            if not isinstance(item, dict):
                raise self._refuse(
                    f"mediaItems[{index}] must be a dict with 'type' and 'url', "
                    f"got {type(item).__name__}"
                )
            missing = [k for k in ("type", "url") if not item.get(k)]
            if missing:
                raise self._refuse(
                    f"mediaItems[{index}] is missing required "
                    f"{', '.join(missing)}"
                )

    def _check_instagram_carousel(self, asset_path: Any, media_items: Any) -> None:
        """
        Instagram's carousel bounds, plus the one cross-argument rule (2026-10-06).

        1..10 items: Instagram's own ceiling, and an empty list is a post with
        no media at all. And when the publish path hands BOTH a single
        `asset_path` and a `mediaItems` list, the single URL must be slide 1 --
        `publish/orchestrator.py` passes the cover's URL as `asset_path` and
        every slide in `mediaItems`, so a disagreement means the bytes uploaded
        and the bytes named in the payload are not the same post. The live
        `zernio_client._publish_body` would quietly prefer the list; the fake
        refuses so a test cannot pass on a payload that disagrees with itself.
        """
        if media_items is None:
            return
        count = len(media_items)
        if not 1 <= count <= 10:
            raise self._refuse(
                f"instagram mediaItems carries {count} items; a post carries "
                f"1 to 10 (Instagram's carousel ceiling)"
            )
        first = media_items[0].get("url") if isinstance(media_items[0], dict) else None
        if asset_path and first and asset_path != first:
            raise self._refuse(
                f"asset_path {asset_path!r} is not mediaItems[0].url {first!r}: "
                f"the cover the orchestrator uploaded and the first slide the "
                f"payload names must be the same object"
            )

    # -- the publish itself ---------------------------------------------------

    def publish(
        self,
        content_item_id: int,
        channel_id: int,
        asset_path: str,
        post_info: dict,
    ) -> dict:
        """
        The bridge publish call. `asset_path` carries a PUBLIC URL, not a path.

        The parameter name is the port's and is not renamed here --
        `tests/test_fakes.py` compares signatures against the Protocol, and D-10
        says swapping a fake for a live adapter must be a transport change and
        nothing else. What crosses this boundary is a publicly-fetchable URL
        because Zernio's Instagram docs require that "media URLs must be publicly
        accessible (no authentication required)" `[CITED]` and expose no direct
        file-upload endpoint for posts -- which is the whole reason D-34 puts
        assets in Supabase Storage.

        Under `partial_write` the same 200-shaped body comes back with the post
        id null. A caller that writes `publications.platform_post_id` from it
        without checking has recorded a post that does not exist (threat
        T-01-13). Absence of an exception is not success.
        """
        self._record(
            "publish",
            content_item_id=content_item_id,
            channel_id=channel_id,
            asset_path=asset_path,
            post_info=post_info,
            platform=self.platform,
        )

        # REQ-002 re-checked AT THE BOUNDARY, not trusted from the guard. The
        # guard is the enforcement point for our own path; this is the check that
        # survives a caller who never ran it -- and the live adapter crosses the
        # same line.
        field = DISCLOSURE_FIELDS.get(self.platform)
        if field is None:
            raise PlatformError(
                f"no AI-disclosure field is confirmed for {self.platform!r} "
                f"(RESEARCH Open Question 2). REQ-002 requires the flag on every "
                f"published item, so this fake refuses rather than publishing "
                f"undisclosed or inventing a field name.",
                payload=self.error_payload,
            )
        if not _disclosed(post_info, field):
            raise PlatformError(
                f"post_info.{field} must be True -- REQ-002 requires the "
                f"AI-disclosure flag on every published item, and non-disclosure "
                f"is the only documented distribution penalty in this space [V]",
                payload=self.error_payload,
            )

        self._check_vocabulary(post_info)
        if self.platform == "instagram":
            self._check_instagram_carousel(asset_path, post_info.get("mediaItems"))

        if self.reject_first_comment and "firstComment" in post_info:
            # See the constructor: a bridge refusing the D-71 field. Raised
            # AFTER the vocabulary checks so a test driving this knob proves
            # the payload was otherwise publishable -- the retry-without-the-
            # field must then succeed, which is the fail-soft contract.
            raise PlatformError(
                "firstComment rejected by the bridge (simulated; the field is "
                "unobserved live -- D-71)",
                payload=self.error_payload,
                status=400,
            )

        # The mandatory pre-flight `[V]`, enforced rather than merely offered.
        # Before the simulated transport failure, because this is a rule the
        # platform applies to the REQUEST -- a payload TikTok would reject
        # outright never becomes a request that might time out and land.
        if self.platform == "tiktok" and not self.creator_info_queried:
            raise PlatformError(
                "creator_info must be queried before a direct TikTok post [V] -- "
                "TikTok documents it as mandatory, and it is also the D-30 gate "
                "endpoint that decided this provider.",
                payload=self.error_payload,
            )

        post_id = f"fake-zernio-{self.platform}-{content_item_id}-{channel_id}"

        if self.landed_despite_failure:
            # Recorded BEFORE the raise: the platform processed it and the
            # caller will never learn so from the response.
            self.published[(content_item_id, channel_id)] = post_id

        self._fail_if_configured()

        if self._partial:
            # T-01-13: a 200-shaped body with the id absent. Now the REAL
            # envelope with `_id` nulled, not an invented wrapper — a partial
            # write that does not look like production is not a partial write
            # this system will ever meet.
            return {
                "post": {
                    "userId": FAKE_USER_ID,
                    "content": "",
                    "mediaItems": [],
                    "platforms": [{"platform": self.platform, "status": "published"}],
                    "status": "published",
                    "_id": None,
                    "createdAt": FAKE_CREATED_AT,
                },
                "message": "Post created successfully",
            }

        self.published[(content_item_id, channel_id)] = post_id
        # `[VERIFIED zernio.com/openapi.json v1.0.4]`, confirmed against the live
        # 201 on 2026-08-31 by creating a draft with no platforms and reading the
        # body. PostCreateResponse wraps the record in `post`, whose own id is
        # `_id`.
        #
        # GROUNDED 2026-09-02 (WINDOWS #4). This used to return
        # `{"data": {"postId": ...}}` — an invented wrapper, honestly labelled
        # PLACEHOLDER because the real envelope was unknown when it was written.
        #
        # That placeholder is why the 2026-08-31 defect survived 838 green tests.
        # Every test using this fake exercised `data.postId`, while production
        # returned `post._id`; the orchestrator's extractor could not read the
        # real shape and recorded a SUCCESSFUL publish as failed. The fake was not
        # wrong about a detail — it was proving the wrong thing, which is exactly
        # the failure `connectors/ports.py` names in its own docstring: "a fake
        # that invents its own shape proves nothing".
        #
        # The envelope is no longer unknown, so it is no longer guessed.
        return {
            "post": {
                "userId": FAKE_USER_ID,
                "content": post_info.get("caption", "") if isinstance(post_info, dict) else "",
                "mediaItems": post_info.get("mediaItems", []) if isinstance(post_info, dict) else [],
                "platforms": [{"platform": self.platform, "status": "published"}],
                "status": "published",
                "_id": post_id,
                "createdAt": FAKE_CREATED_AT,
            },
            "message": "Post created successfully",
        }

    # -- the metrics read (D-42/44, REQ-016) ---------------------------------

    def get_analytics(self, post_id: str) -> AnalyticsResult:
        """
        `GET /analytics/get-analytics?postId=` `[CITED]`.

        Returns the same `AnalyticsResult` shape `connectors/zernio_client.py`
        returns -- imported from `connectors/ports.py` so neither module owns it.
        Plan 02-05's collector is written against this shape and must not be able
        to tell the fake from the live client by its return type, which is the
        whole content of D-10.

        Field names are returned VERBATIM and un-normalized (D-44). The values
        are PLACEHOLDER stand-ins -- what is grounded here is the KEY SET, from
        Zernio's own documentation; no live response has been observed, so no
        number below is a claim about anything.
        """
        self._record("get_analytics", post_id=post_id, platform=self.platform)
        self._fail_if_configured()

        if self.analytics_endpoint_gone:
            # The ROUTER answered, not the post lookup `[V] 2026-08-31]`. Checked
            # before the post-scoped 404 because it is the strictly more general
            # failure: when the path is dead every postId gets this, so a fake
            # that let a post-scoped refusal win would model a world in which
            # one post is special on a path that serves none of them.
            raise AnalyticsEndpointGone(
                "Zernio GET /v1/analytics is not routed [V OBSERVED 2026-08-31]",
                payload=dict(ANALYTICS_ENDPOINT_GONE_PAYLOAD),
                status=404,
            )

        if self.analytics_post_unreadable:
            # A per-post 404 from Zernio's application layer. `status=404` is
            # asserted rather than left None -- unlike `error_status`, which
            # stays None because no 4xx REJECTION status has been observed for
            # the publish path. Here the status IS the observation: 404 is what
            # a "not here" answer is, and `_raise_for_404` keys on it.
            #
            # The BODY, by contrast, is invented and labelled. See
            # POST_UNREADABLE_PAYLOAD_PLACEHOLDER: nothing may be asserted about
            # it, and the client's classification rule is tested elsewhere
            # against shapes that were actually seen.
            raise PostUnreadable(
                "Zernio analytics: 404 for this postId. Cause UNVERIFIED -- "
                "deleted, wrong id, or a provider fault are indistinguishable "
                "in this response.",
                payload=dict(POST_UNREADABLE_PAYLOAD_PLACEHOLDER),
                status=404,
            )

        if self.analytics_all_failed:
            # HTTP 424 `[CITED]`. Typed as a platform error because every
            # platform's sync failed -- there is nothing to read, and the caller
            # must not record zeros as observations.
            raise PlatformError(
                "Zernio analytics: all platforms failed (424) [CITED]",
                payload=self.error_payload,
            )

        rate_limit = RateLimit(limit=1000, remaining=999, reset="PLACEHOLDER")

        if self.analytics_pending:
            # HTTP 202 `[CITED]` -- accepted, still syncing. NOT an error and NOT
            # an empty success: the post exists and the numbers are not ready.
            # A collector that treated this as a failed reading would let D-43's
            # gap detector page about a reading that was merely early.
            return AnalyticsResult(
                payload={"data": {}, "_shape": "PLACEHOLDER"},
                pending=True,
                rate_limit=rate_limit,
            )

        # PLACEHOLDER values under CITED keys. The distinction matters: a caller
        # that keys off these names is safe, a caller that asserts on these
        # numbers is asserting about nothing.
        data: dict[str, Any] = {name: "PLACEHOLDER" for name in ANALYTICS_FIELDS}
        if self.platform == "instagram":
            data.update({name: "PLACEHOLDER" for name in INSTAGRAM_ANALYTICS_FIELDS})

        if self._partial:
            # The analytics equivalent of T-01-13: a 200-shaped body whose
            # identifying field is absent. A collector that writes rows keyed on
            # a missing postId attributes numbers to no publication.
            data["postId"] = None
        else:
            data["postId"] = post_id

        return AnalyticsResult(
            payload={"data": data, "_shape": "PLACEHOLDER"},
            pending=False,
            rate_limit=rate_limit,
        )

    def get_analytics_for_day(self, day, platform_post_id=None) -> AnalyticsResult:
        """
        The per-day analytics read (D-72), modelled by DELEGATING to
        `get_analytics`.

        The live client reads a different endpoint (`daily-metrics`, keyed on the
        account and date) because the per-post one is broken; the fake does not
        need to model two transports to prove the collector's contract. It
        records the post id and reuses every failure flag and placeholder shape
        `get_analytics` already carries, so a subclass that overrides
        `get_analytics` (the collector tests' NumericZernio etc.) drives this path
        unchanged. `_observations` accepts the `{"data": {...}}` envelope this
        returns exactly as it accepts the live client's flat body.
        """
        return self.get_analytics(platform_post_id)

    # -- the recovery probe (D-14) -------------------------------------------

    def published_post_id(self, content_item_id: int, channel_id: int) -> str | None:
        """
        "Did the effect happen?" -- answered by asking the platform, not by guessing.

        `db/outbox.py` ships no `recover()` on purpose (D-14): probing is
        per-kind and belongs to whoever owns the kind. For `kind='publish'` the
        probe has to be keyed on something known BEFORE the platform call, since
        after a crash there is no in-memory response and no post id -- which
        leaves the deterministic (content_item_id, channel_id) pair the
        idempotency key is already built from.

        **The live client deliberately does NOT implement this** (resolved in
        plan 02-04): Zernio documents no lookup by a caller-supplied external
        reference. `get-analytics` accepts Zernio's post id or the PLATFORM's
        post id `[CITED]` -- both values a successful publish RESPONSE would have
        carried, and after a crash we hold neither. So the orchestrator's
        `getattr` misses, `NeedsOperator` is raised, the marker is left and
        nothing is retried. COVERAGE.md records the absence.

        This fake keeps the method because the ORCHESTRATOR's probe-and-recover
        path is real code that must stay tested: without a fake that can answer,
        `test_a_timeout_that_actually_landed_is_not_double_posted` could not
        exist, and the branch would be dead until the day a provider ships the
        endpoint. A fake modelling a capability no live adapter has is honest so
        long as nobody reads it as evidence that Zernio has one -- hence this
        paragraph.
        """
        return self.published.get((content_item_id, channel_id))

    def publish_call_count(self, content_item_id: int, channel_id: int) -> int:
        """How many times `publish` was CALLED for this pair (landed or not)."""
        return sum(
            1
            for call in self.calls
            if call["method"] == "publish"
            and call["content_item_id"] == content_item_id
            and call["channel_id"] == channel_id
        )
