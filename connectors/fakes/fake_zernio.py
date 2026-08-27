"""
The Zernio bridge publisher fake (D-08, D-30, D-31).

Provenance of every shape in this file
--------------------------------------
Transcribed from docs.zernio.com on 2026-08-27 and recorded in
`.planning/phases/02-publish-path/02-RESEARCH.md` "Code Examples", which is the
source this file copies from. Tagged per CLAUDE.md's evidence discipline:

  `[CITED]` Instagram  `isAiGenerated` -- documented as covering "feed posts,
                       Reels, Stories, and carousels", so Instagram can apply
                       its AI-generated label.
  `[CITED]` TikTok     `video_made_with_ai` -- the disclosure flag. Documented
                       as OPTIONAL by Zernio; REQ-002 makes it mandatory here.
                       Its applicability to PHOTO posts is UNCONFIRMED (CONTEXT
                       Must Verify #2) and is not asserted anywhere below.
  `[CITED]` TikTok     `GET /accounts/{accountId}/tiktok/creator-info` returning
                       `privacyLevels`, `postingLimits`, `commercialContentTypes`.
                       This endpoint is why Zernio was selected and Ayrshare was
                       disqualified (D-30) -- it is the one thing a bridge cannot
                       be without and still satisfy `PublisherPort.creator_info`.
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
Plan 02-03 grounds the full contract against a live response.

The recorded absence, faked faithfully
--------------------------------------
`creator_info()` RAISES `AccountStatusUnavailable` for an Instagram or Facebook
instance. That is not a stub and not laziness: Zernio documents no
account-status endpoint for either platform, and COVERAGE.md records both as
OPT-OUT *recorded absences*. A fake that returned a plausible Instagram
creator-info body would be inventing an endpoint, and -- worse -- the
orchestrator's graceful-skip path would then never be exercised by any test,
so the one code path that keeps Instagram publishable would be unproven.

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
"""

from __future__ import annotations

from typing import Any

from connectors.fakes.base import FakeAdapterBase
from connectors.ports import AccountStatusUnavailable, FailMode, PlatformError

__all__ = ["DISCLOSURE_FIELDS", "PLATFORMS", "FakeZernioPublisher"]

# Platforms one Zernio adapter carries (D-31). Lowercase, matching the
# `channels.platform` convention already established by `tests/test_outbox.py`.
PLATFORMS = ("instagram", "facebook", "tiktok")

#: Platform -> the field in `post_info` carrying the AI-disclosure flag.
#:
#: This is a SECOND copy of the mapping `publish/guard.py` holds, and the
#: duplication is deliberate rather than an oversight. `fake_tiktok.py` sets the
#: precedent and states the reason: `publish()` re-checks the flag at the
#: boundary rather than trusting that a guard ran, "which is where the check has
#: to be if it is to mean anything for an adapter that was written without
#: reading the helper". The live adapter (plan 02-04) crosses this same boundary.
#: Drift between the two copies is caught by a test that compares them
#: (`tests/test_publish_idempotency.py`), so the defence-in-depth is bought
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

# Platforms for which Zernio documents NO account-status endpoint. COVERAGE.md
# records these as OPT-OUT recorded absences, not as untested choices.
NO_ACCOUNT_STATUS_ENDPOINT = ("instagram", "facebook")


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

        if self._partial:
            return {"data": {}}

        return {
            "data": {
                # `[CITED]` -- the three field names Zernio's TikTok creator-info
                # endpoint is documented to return.
                "privacyLevels": [
                    "PUBLIC_TO_EVERYONE",
                    "MUTUAL_FOLLOW_FRIENDS",
                    "FOLLOWER_OF_CREATOR",
                    "SELF_ONLY",
                ],
                # PLACEHOLDER: the SHAPE of postingLimits and
                # commercialContentTypes was not transcribed -- only that the
                # fields exist. Values below are stand-ins and plan 02-03 must
                # re-transcribe before anything branches on them.
                "postingLimits": "PLACEHOLDER",
                "commercialContentTypes": "PLACEHOLDER",
                "accountId": self.account_id,
            },
            "_shape": "PLACEHOLDER",
        }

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

        post_id = f"fake-zernio-{self.platform}-{content_item_id}-{channel_id}"

        if self.landed_despite_failure:
            # Recorded BEFORE the raise: the platform processed it and the
            # caller will never learn so from the response.
            self.published[(content_item_id, channel_id)] = post_id

        self._fail_if_configured()

        if self._partial:
            # PLACEHOLDER envelope, id nulled. Threat T-01-13.
            return {"data": {"postId": None}, "_shape": "PLACEHOLDER"}

        self.published[(content_item_id, channel_id)] = post_id
        return {
            # PLACEHOLDER: the envelope around the id is not transcribed.
            # `postId` is the parameter name Zernio's analytics endpoint accepts
            # `[CITED: docs.zernio.com/analytics/get-analytics]`, so it is the
            # least-invented key available -- but the wrapper is not claimed.
            "data": {"postId": post_id},
            "_shape": "PLACEHOLDER",
        }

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

        For the live adapter (plan 02-04) this maps to a Zernio lookup by our own
        external reference. Whether Zernio exposes one is UNRESOLVED. If it does
        not, the live adapter must NOT implement this method -- and
        `publish/orchestrator.py` then refuses to retry blind and pages instead,
        which is the honest outcome. A probe that guessed would be worse than no
        probe: it would turn a known-uncertain state into a confident wrong one.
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
