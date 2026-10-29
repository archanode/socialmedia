"""
Zernio-specific contract tests, beyond what the FAKES matrix covers.

What this file is FOR, given `tests/test_fakes.py` exists
---------------------------------------------------------
The matrix in `tests/test_fakes.py` proves the generic properties every fake
owes: port conformance, every fail mode honoured, a failed call still recorded,
an unknown mode refused at construction. Registering `FakeZernioPublisher` there
buys all of that for free.

What it cannot cover is anything specific to THIS provider's contract, because
the matrix is deliberately written once for four unrelated fakes. That is what
this file is: the transcribed per-platform vocabularies, the mandatory
creator-info ordering TikTok documents `[V]`, the recorded absence for Instagram
and Facebook, the REQ-002 boundary refusal per platform, the account-scoping
property RESEARCH Pitfall 2 warns about, and the PLACEHOLDER discipline that
keeps an untranscribed shape from being mistaken for an observed one.

It also holds the live client's contract tests (`connectors/zernio_client.py`).
They live here rather than in a separate module because the whole claim D-10
makes is that the fake and the live client are the SAME contract over different
transports -- and a claim about two things is best asserted where both are in
scope. Every live-client test drives `httpx.MockTransport`; none makes a network
call or reads a real secret.
"""

from __future__ import annotations

import inspect

import httpx
import pytest

from connectors.fakes.fake_zernio import (
    ANALYTICS_ENDPOINT_GONE_PAYLOAD,
    ANALYTICS_FIELDS,
    DISCLOSURE_FIELDS,
    FOREIGN_TRACK_FIELDS,
    INSTAGRAM_ANALYTICS_FIELDS,
    INSTAGRAM_FIELDS,
    POST_UNREADABLE_PAYLOAD_PLACEHOLDER,
    PRIVACY_LEVELS,
    TIKTOK_FIELDS,
    TIKTOK_LEGAL_FIELDS,
    FakeZernioPublisher,
)
from connectors.ports import (
    AccountStatusUnavailable,
    AnalyticsEndpointGone,
    AnalyticsResult,
    PlatformError,
    PostUnreadable,
    PublisherPort,
    RateLimit,
)
from connectors.zernio_client import (
    ANALYTICS_PATH,
    API_KEY_ENTRY,
    NO_ACCOUNT_STATUS_ENDPOINT,
    PUBLISH_PATH,
    AllPlatformsFailed,
    PublishResponseUnrecognised,
    RateLimited,
    UrlOwnershipUnverified,
    ZernioNotConfigured,
    ZernioPublisher,
)

FAKE_KEY = "zernio-test-key-not-a-real-secret"

# Minimal payloads that satisfy each platform's boundary checks. Written out
# rather than produced by `connectors/payload_builders.py`, deliberately: the
# whole point of the fake's boundary re-check is that it survives a caller who
# never ran the builder, and a test that used the builder could not tell the
# difference between the check working and the builder working.
TIKTOK_POST_INFO = {
    "privacy_level": "SELF_ONLY",
    "video_made_with_ai": True,
    "content_preview_confirmed": True,
    "express_consent_given": True,
}
INSTAGRAM_POST_INFO = {"isAiGenerated": True}
FACEBOOK_POST_INFO = {
    "mediaItems": [{"type": "image", "url": "https://example.invalid/a.jpg"}],
    "provenance_info": {"is_gen_ai": True, "provenance_type": "C2PA"},
}
POST_INFO = {
    "tiktok": TIKTOK_POST_INFO,
    "instagram": INSTAGRAM_POST_INFO,
    "facebook": FACEBOOK_POST_INFO,
}

ASSET_URL = "https://example.invalid/asset.jpg"


def make(platform: str, **kwargs) -> FakeZernioPublisher:
    fake = FakeZernioPublisher(platform=platform, **kwargs)
    if platform == "tiktok":
        fake.creator_info()  # the mandatory pre-flight [V]
    return fake


def publish(fake: FakeZernioPublisher, **overrides):
    post_info = dict(POST_INFO[fake.platform])
    post_info.update(overrides)
    return fake.publish(1, 2, ASSET_URL, post_info)


# ---------------------------------------------------------------------------
# The recorded absence: account status exists for TikTok and for nothing else
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("platform", ["instagram", "facebook"])
def test_creator_info_raises_the_typed_recorded_absence(platform):
    """
    Zernio documents no account-status endpoint for Instagram or Facebook.

    Asserted in BOTH directions in this file (see the TikTok test below) because
    a one-directional test passes just as well against a fake that raises for
    every platform -- which would block TikTok's pre-flight entirely and take the
    D-30 gate endpoint with it.
    """
    fake = FakeZernioPublisher(platform=platform)
    with pytest.raises(AccountStatusUnavailable) as exc:
        fake.creator_info()
    assert "recorded absence" in str(exc.value)
    assert fake.creator_info_queried is False


def test_creator_info_returns_the_documented_tiktok_shape():
    """`[CITED]` The three field names Zernio documents for this endpoint."""
    fake = FakeZernioPublisher(platform="tiktok")
    data = fake.creator_info()["data"]
    assert data["privacyLevels"] == list(PRIVACY_LEVELS)
    assert "postingLimits" in data
    assert "commercialContentTypes" in data
    assert fake.creator_info_queried is True


@pytest.mark.parametrize("fail_mode", ["timeout", "4xx", "network_reset"])
def test_the_ordering_flag_is_set_after_the_raising_modes_not_before(fail_mode):
    """
    A call that failed is not a call that answered.

    `creator_info_queried` gates `publish()`. Setting it before the raising modes
    would let a publish proceed on the strength of a pre-flight that never
    returned -- which is exactly the "mandatory step nothing checks" the
    enforcement exists to prevent, reintroduced one line earlier.
    """
    fake = FakeZernioPublisher(platform="tiktok", fail_mode=fail_mode)
    with pytest.raises((TimeoutError, ConnectionResetError, PlatformError)):
        fake.creator_info()
    assert fake.creator_info_queried is False


def test_partial_write_still_counts_as_a_received_body():
    """`partial_write` IS a 200. The flag is set; the body is short."""
    fake = FakeZernioPublisher(platform="tiktok", fail_mode="partial_write")
    assert fake.creator_info() == {"data": {}}
    assert fake.creator_info_queried is True


def test_the_fake_and_the_live_client_agree_on_where_account_status_is_absent():
    """
    Drift here would be invisible and expensive.

    `publish/orchestrator.py` maps `AccountStatusUnavailable` to a logged skip.
    If the fake raised it for Instagram and the live client did not, every test
    would exercise the skip path and production would exercise a hard failure --
    the fake would be proving the opposite of what runs.
    """
    from connectors.fakes import fake_zernio

    assert fake_zernio.NO_ACCOUNT_STATUS_ENDPOINT == NO_ACCOUNT_STATUS_ENDPOINT


# ---------------------------------------------------------------------------
# Per-account instances (RESEARCH Pattern 2 / Pitfall 2)
# ---------------------------------------------------------------------------


def test_two_instances_are_account_scoped_and_share_no_state():
    """
    RESEARCH Pitfall 2's warning sign, made into a test.

    `PublisherPort.creator_info()` takes zero parameters, so the account has to
    be closed over at construction. The failure mode of getting this wrong is a
    shared singleton that answers for whichever account was constructed last --
    silently correct in a single-account test suite and wrong the moment D-31's
    "one adapter, many accounts" becomes real.
    """
    one = FakeZernioPublisher(platform="tiktok", account_id="acct-one")
    two = FakeZernioPublisher(platform="tiktok", account_id="acct-two")

    assert one.creator_info()["data"]["accountId"] == "acct-one"
    assert two.creator_info()["data"]["accountId"] == "acct-two"

    # Ordering state is per instance too: querying one must not satisfy the
    # other's mandatory pre-flight.
    assert one.creator_info_queried is True
    fresh = FakeZernioPublisher(platform="tiktok", account_id="acct-three")
    assert fresh.creator_info_queried is False

    one.publish(1, 2, ASSET_URL, TIKTOK_POST_INFO)
    assert two.published == {}


def test_an_unknown_platform_is_refused_at_construction():
    with pytest.raises(ValueError):
        FakeZernioPublisher(platform="threads")


# ---------------------------------------------------------------------------
# The mandatory pre-flight, enforced rather than offered
# ---------------------------------------------------------------------------


def test_tiktok_publish_before_creator_info_is_refused():
    """
    `[V]` TikTok documents creator_info as mandatory before a direct post.

    A fake that merely OFFERED the method would let Phase 2 write a publish path
    that skips it and discover the rule during an app audit instead of in a test.
    """
    fake = FakeZernioPublisher(platform="tiktok")
    with pytest.raises(PlatformError) as exc:
        fake.publish(1, 2, ASSET_URL, TIKTOK_POST_INFO)
    assert "creator_info" in str(exc.value)
    assert fake.published == {}


@pytest.mark.parametrize("platform", ["instagram", "facebook"])
def test_the_ordering_rule_is_not_applied_where_no_endpoint_exists(platform):
    """
    Instagram and Facebook have no account-status endpoint to query first.

    Requiring a pre-flight there would make every Instagram publish impossible,
    which is the mirror-image error of skipping TikTok's.
    """
    fake = FakeZernioPublisher(platform=platform)
    assert publish(fake)["post"]["_id"] is not None


# ---------------------------------------------------------------------------
# REQ-002 at the boundary, per platform
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("platform", ["instagram", "facebook", "tiktok"])
@pytest.mark.parametrize("bad", [False, None, 0, "true", 1])
def test_publish_refuses_an_undisclosed_payload_on_every_platform(platform, bad):
    """
    Absent and present-but-not-`True` refuse identically, on all three platforms.

    `1` and `"true"` are in the parametrization on purpose: both are truthy and
    neither is a disclosure. A truthiness check here is how REQ-002 quietly
    becomes "something roughly like disclosure was present".
    """
    fake = make(platform)
    field = DISCLOSURE_FIELDS[platform]
    post_info = dict(POST_INFO[platform])

    if "." in field:
        head, leaf = field.split(".", 1)
        post_info[head] = dict(post_info[head])
        post_info[head][leaf] = bad
    else:
        post_info[field] = bad

    with pytest.raises(PlatformError) as exc:
        fake.publish(1, 2, ASSET_URL, post_info)
    assert field.split(".")[-1] in str(exc.value)
    assert fake.published == {}


@pytest.mark.parametrize("platform", ["instagram", "facebook", "tiktok"])
def test_publish_refuses_a_payload_with_the_disclosure_field_absent(platform):
    fake = make(platform)
    field = DISCLOSURE_FIELDS[platform]
    post_info = {k: v for k, v in POST_INFO[platform].items() if k != field.split(".")[0]}
    with pytest.raises(PlatformError):
        fake.publish(1, 2, ASSET_URL, post_info)


def test_a_flat_facebook_provenance_key_does_not_count_as_disclosure():
    """
    The dotted path is resolved, not string-matched.

    `{"provenance_info.is_gen_ai": True}` is a dict with one oddly-named key and
    no provenance object at all. Meta requires the nested shape `[V]`, so a flat
    key discloses nothing while looking, to a grep, exactly like disclosure.
    """
    fake = FakeZernioPublisher(platform="facebook")
    post_info = {
        "mediaItems": [{"type": "image", "url": ASSET_URL}],
        "provenance_info.is_gen_ai": True,
    }
    with pytest.raises(PlatformError):
        fake.publish(1, 2, ASSET_URL, post_info)


@pytest.mark.parametrize("platform", ["instagram", "tiktok"])
def test_another_platforms_disclosure_field_is_refused(platform):
    """
    A payload disclosing under the wrong platform's key discloses nothing.

    This is the same REQ-002 failure as an absent flag, wearing a different
    spelling -- and it is the one a human reviewer is most likely to wave
    through, because the payload visibly contains a disclosure flag.
    """
    other = "tiktok" if platform == "instagram" else "instagram"
    fake = make(platform)
    post_info = dict(POST_INFO[platform])
    post_info[DISCLOSURE_FIELDS[other]] = True
    with pytest.raises(PlatformError) as exc:
        fake.publish(1, 2, ASSET_URL, post_info)
    assert DISCLOSURE_FIELDS[other] in str(exc.value)


# ---------------------------------------------------------------------------
# Field-vocabulary discipline
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("foreign", sorted(FOREIGN_TRACK_FIELDS))
@pytest.mark.parametrize("platform", ["instagram", "facebook", "tiktok"])
def test_direct_api_track_fields_are_refused_on_the_bridge_track(foreign, platform):
    """
    `is_aigc` and friends belong to the TikTok DIRECT-API track, not the bridge.

    02-PATTERNS names this hazard explicitly. It is the dangerous kind: a payload
    carrying `is_aigc: True` reads to a human as disclosed while carrying no
    field the bridge forwards, so the review that would catch a missing flag
    passes it.
    """
    fake = make(platform)
    post_info = dict(POST_INFO[platform])
    post_info[foreign] = True
    with pytest.raises(PlatformError) as exc:
        fake.publish(1, 2, ASSET_URL, post_info)
    assert foreign in str(exc.value)


def test_an_unconfirmed_field_name_is_not_refused():
    """
    `caption`'s Zernio field name is UNCONFIRMED, and it still has to publish.

    The fake refuses fields known to belong elsewhere; it does NOT refuse every
    field absent from a transcription that is not known to be complete. Refusing
    `caption` would be encoding a guess ("the vocabulary we transcribed is the
    whole vocabulary") as an assertion -- which is the same evidence error as
    inventing a shape, pointed the other way.
    """
    fake = FakeZernioPublisher(platform="instagram")
    assert publish(fake, caption="hello")["post"]["_id"] is not None


@pytest.mark.parametrize("level", ["PUBLIC", "public_to_everyone", "", 0])
def test_tiktok_refuses_a_privacy_level_outside_the_transcribed_enum(level):
    fake = make("tiktok")
    with pytest.raises(PlatformError) as exc:
        publish(fake, privacy_level=level)
    assert "privacy_level" in str(exc.value)


def test_tiktok_refuses_a_payload_naming_no_privacy_level():
    """
    Never defaulted -- not even to the safe value.

    Defaulting to SELF_ONLY would look safe and would be worse: REQ-032's cap is
    a decision, and a boundary that quietly makes it for a caller who forgot has
    turned an invariant into a convenience. A payload naming no level lets TikTok
    choose, which is the silent-visibility failure D-32 exists to catch.
    """
    fake = make("tiktok")
    post_info = {k: v for k, v in TIKTOK_POST_INFO.items() if k != "privacy_level"}
    with pytest.raises(PlatformError) as exc:
        fake.publish(1, 2, ASSET_URL, post_info)
    assert "privacy_level" in str(exc.value)


@pytest.mark.parametrize("legal_field", TIKTOK_LEGAL_FIELDS)
@pytest.mark.parametrize("bad", [False, None, "yes"])
def test_tiktok_refuses_a_payload_missing_a_required_legal_confirmation(
    legal_field, bad
):
    """
    `[CITED]` TikTok's rule, not our policy.

    A payload without these is one the platform is entitled to reject and that
    we would have no defence for having sent.
    """
    fake = make("tiktok")
    with pytest.raises(PlatformError) as exc:
        publish(fake, **{legal_field: bad})
    assert legal_field in str(exc.value)


@pytest.mark.parametrize(
    "media_items",
    [
        {"children": [{"type": "image", "url": ASSET_URL}]},  # Meta's wrapper
        "https://example.invalid/a.jpg",  # a bare URL
        [{"type": "image"}],  # missing url
        [{"url": ASSET_URL}],  # missing type
        ["https://example.invalid/a.jpg"],  # a list of strings
    ],
)
def test_media_items_must_be_a_flat_array_of_type_url_dicts(media_items):
    """
    `[CITED]` Zernio's carousel shape is FLAT. Meta's Graph API nests `children`.

    Anyone arriving from Meta's docs reaches for the nested shape, and a
    permissive boundary would accept it here and have it rejected by the bridge
    much later -- on the far side of an upload that already happened.
    """
    fake = FakeZernioPublisher(platform="instagram")
    with pytest.raises(PlatformError):
        publish(fake, mediaItems=media_items)


@pytest.mark.parametrize("media_items", [None, []])
def test_a_facebook_payload_with_no_media_is_refused(media_items):
    """
    REQ-029 approached from the other side.

    A Facebook post with no `mediaItems` is text-only or link-only, and 'never a
    link post' is a locked project decision. So this is not input validation, it
    is the requirement.
    """
    fake = FakeZernioPublisher(platform="facebook")
    post_info = dict(FACEBOOK_POST_INFO)
    if media_items is None:
        del post_info["mediaItems"]
    else:
        post_info["mediaItems"] = media_items
    with pytest.raises(PlatformError) as exc:
        fake.publish(1, 2, ASSET_URL, post_info)
    assert "REQ-029" in str(exc.value)


def test_instagram_does_not_require_media_items():
    """
    The asymmetry with Facebook is evidence-shaped, not preference-shaped.

    Facebook's requirement comes from REQ-029, a locked decision about the post's
    medium. Instagram's single-media shape was simply not transcribed, and
    "we did not transcribe it" is not "it is forbidden".
    """
    fake = FakeZernioPublisher(platform="instagram")
    assert publish(fake)["post"]["_id"] is not None


def test_the_transcribed_vocabularies_match_the_payload_builders():
    """
    Two independent transcriptions of the same docs, compared.

    `connectors/payload_builders.py` and this fake each transcribed Zernio's
    field lists from `docs.zernio.com`. Neither imports the other's -- a boundary
    check that imported its vocabulary from the layer it checks would agree with
    that layer even when the layer is wrong. Comparing them is what pays for the
    duplication: a drift is a transcription error in one of the two, and a test
    failure is a much better place to learn that than a live 4xx.
    """
    from connectors import payload_builders

    assert PRIVACY_LEVELS == payload_builders.PRIVACY_LEVELS
    assert set(TIKTOK_FIELDS) == set(payload_builders.TIKTOK_FIELDS)
    assert set(INSTAGRAM_FIELDS) == set(payload_builders.INSTAGRAM_FIELDS)


# ---------------------------------------------------------------------------
# Analytics (D-42/44, REQ-016) -- the source plan 02-05's collector is written to
# ---------------------------------------------------------------------------


def test_analytics_returns_the_documented_cross_platform_field_set():
    fake = FakeZernioPublisher(platform="tiktok")
    result = fake.get_analytics("post-1")
    assert isinstance(result, AnalyticsResult)
    assert result.pending is False
    assert set(ANALYTICS_FIELDS) <= set(result.payload["data"])


def test_instagram_analytics_carries_the_platform_exclusive_extras():
    """
    `[CITED]` Five fields the endpoint returns only for Instagram.

    Included so plan 02-05's collector is written against a source where the
    per-platform difference actually exists -- a fake that returned the same keys
    everywhere would let a collector hardcode one field set and fail on the wire.
    """
    instagram = FakeZernioPublisher(platform="instagram").get_analytics("p")
    tiktok = FakeZernioPublisher(platform="tiktok").get_analytics("p")
    assert set(INSTAGRAM_ANALYTICS_FIELDS) <= set(instagram.payload["data"])
    assert not set(INSTAGRAM_ANALYTICS_FIELDS) & set(tiktok.payload["data"])


def test_analytics_pending_is_a_state_not_an_error():
    """
    HTTP 202 means accepted-and-still-syncing `[CITED]`, not failed.

    Collapsing it into an exception would make the collector treat "come back
    later" and "this failed" identically, and D-43's gap detector would then page
    about a reading that was merely early -- an alert channel that cries wolf is
    one the operator stops reading, which is worse than the gap.
    """
    fake = FakeZernioPublisher(platform="tiktok", analytics_pending=True)
    result = fake.get_analytics("post-1")
    assert result.pending is True
    assert result.payload["_shape"] == "PLACEHOLDER"


def test_analytics_all_failed_raises():
    """HTTP 424 `[CITED]`: nothing to read, and zeros must not be recorded."""
    fake = FakeZernioPublisher(platform="tiktok", analytics_all_failed=True)
    with pytest.raises(PlatformError):
        fake.get_analytics("post-1")


def test_analytics_carries_a_rate_limit_budget():
    """D-45: the budget arrives on the SUCCESS path, or it arrives too late."""
    result = FakeZernioPublisher(platform="tiktok").get_analytics("p")
    assert isinstance(result.rate_limit, RateLimit)
    assert result.rate_limit.remaining is not None


def test_analytics_partial_write_nulls_the_identifying_field():
    """
    T-01-13's analytics twin: a 200-shaped body with no `postId`.

    A collector that writes `metrics_timeseries` rows without checking would
    attribute numbers to no publication at all.
    """
    fake = FakeZernioPublisher(platform="tiktok", fail_mode="partial_write")
    assert fake.get_analytics("post-1").payload["data"]["postId"] is None


# ---------------------------------------------------------------------------
# PLACEHOLDER discipline (D-08)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "call",
    [
        lambda: FakeZernioPublisher(platform="tiktok").creator_info(),
        # The three publish envelopes were removed on 2026-09-02: they are no
        # longer untranscribed. Confirmed against the live 201 on 2026-08-31,
        # and the fake now returns that shape — see
        # test_the_publish_envelope_is_grounded below.
        lambda: FakeZernioPublisher(platform="tiktok").get_analytics("p").payload,
        lambda: FakeZernioPublisher(
            platform="tiktok", analytics_pending=True
        ).get_analytics("p").payload,
    ],
)
def test_every_untranscribed_envelope_announces_itself(call):
    """
    An untranscribed shape says so, in the payload, not only in a comment.

    A comment is invisible to a caller reading its own logs. `_shape:
    PLACEHOLDER` in the body means somebody who ends up depending on these keys
    finds the marker in their own output rather than discovering the mismatch
    against a live endpoint.
    """
    assert call()["_shape"] == "PLACEHOLDER"


def test_the_untranscribed_creator_info_values_are_marked_in_place():
    data = FakeZernioPublisher(platform="tiktok").creator_info()["data"]
    assert data["postingLimits"] == "PLACEHOLDER"
    assert data["commercialContentTypes"] == "PLACEHOLDER"


def test_no_error_status_is_invented():
    """
    Zernio's error envelope was not found (Open Question 7).

    A plausible-looking 400 would hand callers a shape to branch on that nobody
    has observed a server emit, and the mismatch would surface as a live
    integration bug instead of a test failure.
    """
    assert FakeZernioPublisher().error_status is None
    assert "PLACEHOLDER" in str(FakeZernioPublisher().error_payload)


# ===========================================================================
# The LIVE client (connectors/zernio_client.py) -- same contract, real transport
# ===========================================================================


@pytest.fixture()
def secret(monkeypatch):
    """
    The API key, without touching the machine-scoped store.

    Patched on `connectors.zernio_client` rather than on `ops.secrets` so the
    test exercises the module's own lookup, which is what D-22 constrains.
    """
    monkeypatch.setattr(
        "connectors.zernio_client.get_secret",
        lambda name: FAKE_KEY if name == API_KEY_ENTRY else None,
    )


def client(platform="tiktok", handler=None, account_id="acct-1") -> ZernioPublisher:
    handler = handler or (lambda request: httpx.Response(200, json={"data": {"postId": "p1"}}))
    return ZernioPublisher(
        account_id=account_id,
        platform=platform,
        transport=httpx.MockTransport(handler),
    )


def test_the_live_client_satisfies_the_port_structurally(secret):
    """
    `isinstance` against a Protocol checks METHOD NAMES and nothing else.

    So the signatures are compared explicitly. D-10's claim -- swapping the fake
    for this is a transport change and nothing else -- is a claim about
    signatures, and `tests/test_fakes.py` makes exactly this comparison for every
    fake. The live client is not in that matrix (it is not a fake), so it is
    compared here or nowhere.
    """
    live = client()
    assert isinstance(live, PublisherPort)
    for name in PublisherPort.__protocol_attrs__:
        port_params = [
            p for p in inspect.signature(getattr(PublisherPort, name)).parameters
            if p != "self"
        ]
        live_params = list(inspect.signature(getattr(live, name)).parameters)
        assert live_params == port_params, f"{name} diverges from the port"


def test_the_live_client_exposes_exactly_three_request_surfaces():
    """
    D-33/REQ-003, asserted on the class rather than only in the AST tripwire.

    The tripwire in `tests/test_permission_discipline.py` scans for forbidden
    NAMES; this asserts the positive form -- that the public surface is the three
    the coverage matrix says INTEGRATE and nothing else. The two fail
    differently: a method named `send_dm` trips the tripwire, a method named
    `reach_out` trips this.
    """
    public = {
        n
        for n in dir(ZernioPublisher)
        if not n.startswith("_") and callable(getattr(ZernioPublisher, n, None))
    }
    # `get_analytics_for_day` (D-72) is a second analytics READ -- the working
    # per-day account endpoint the broken per-post one drove us to -- so it is
    # the same INTEGRATE class as `get_analytics`, never an outbound surface.
    # `instagram_audio` (482a408) is a GET of the IG audio CATALOGUE for Reels
    # soundtracks -- a read of Instagram's library that touches no other user,
    # so it sits in the same read class.
    # `platform_post_url` (2026-10-29) is a GET of OUR OWN published post, for
    # the share queue's link -- a read, and the human does the share.
    assert public == {
        "creator_info",
        "publish",
        "get_analytics",
        "get_analytics_for_day",
        "instagram_audio",
        "platform_post_url",
    }


def test_the_live_client_does_not_offer_the_recovery_probe():
    """
    Plan 02-01's forward obligation, resolved by ABSENCE and pinned here.

    Zernio documents no lookup by our own external reference: `get-analytics`
    accepts Zernio's post id or the PLATFORM's post id, both of which a
    successful publish RESPONSE carries -- and after the crash this probe exists
    for, we hold neither. So `publish/orchestrator._probe_published`'s `getattr`
    must MISS, raise `NeedsOperator`, leave the marker and retry nothing.

    This test exists because the honest behaviour here is an absence, and an
    absence nobody asserts is one somebody later fills in helpfully. If Zernio
    ships such an endpoint, delete this test deliberately -- do not satisfy it by
    pointing a probe at an endpoint that answers a different question.
    """
    assert not hasattr(ZernioPublisher, "published_post_id")


@pytest.mark.parametrize("platform", ["instagram", "facebook"])
def test_the_live_client_raises_the_recorded_absence_without_calling_out(
    secret, platform
):
    """No endpoint means no request -- not a request that fails."""
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, json={})

    with pytest.raises(AccountStatusUnavailable):
        client(platform=platform, handler=handler).creator_info()
    assert calls == []


def test_the_live_client_calls_the_documented_creator_info_path(secret):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"data": {"privacyLevels": []}})

    client(account_id="acct-77", handler=handler).creator_info()
    assert "/accounts/acct-77/tiktok/creator-info" in seen["url"]


def test_the_api_key_never_reaches_a_url(secret):
    """
    The reasoned absence of an httpx redacting filter, kept honest.

    `notify/telegram.py` needs one because Telegram's token is a URL PATH
    SEGMENT and httpx logs every request line at INFO (T-01-22, observed).
    Zernio's key is a HEADER under Assumption A4, so no filter is installed --
    and this test is what makes that reasoning falsifiable rather than a comment.
    If A4 turns out to be wrong and the key moves into a query parameter, this
    fails and the filter becomes mandatory.
    """
    urls = []

    def handler(request):
        urls.append(str(request.url))
        assert request.headers.get("Authorization") == f"Bearer {FAKE_KEY}"
        return httpx.Response(200, json={"data": {"postId": "p1"}})

    live = client(handler=handler)
    live.creator_info()
    live.publish(1, 2, ASSET_URL, TIKTOK_POST_INFO)
    live.get_analytics("post-1")

    assert len(urls) == 3
    for url in urls:
        assert FAKE_KEY not in url


def test_a_missing_secret_is_a_configuration_error_not_a_transport_error(monkeypatch):
    """
    Fetched OUTSIDE the try, telegram-style.

    Inside it, a missing secret would be rewritten by the broad handler into
    "Zernio POST failed", sending whoever reads the log to look at the network.
    """
    monkeypatch.setattr("connectors.zernio_client.get_secret", lambda name: None)
    with pytest.raises(ZernioNotConfigured) as exc:
        client().creator_info()
    assert "ops.store_secret" in str(exc.value)


def test_the_key_is_fetched_per_call_and_never_cached_on_the_instance(secret):
    """
    D-22: no constructor holds a credential, and no instance keeps one.

    Asserted two ways because either alone is weak: the instance's `__dict__` is
    checked for the value, and the lookup is counted across calls -- a client
    that fetched once and cached would pass the first check by storing it under a
    name the second one catches.
    """
    fetches = []

    def counting_get_secret(name):
        fetches.append(name)
        return FAKE_KEY

    live = client()
    assert FAKE_KEY not in repr(live.__dict__)

    import connectors.zernio_client as mod

    original = mod.get_secret
    mod.get_secret = counting_get_secret
    try:
        live.creator_info()
        live.creator_info()
    finally:
        mod.get_secret = original
    assert fetches == [API_KEY_ENTRY, API_KEY_ENTRY]


def test_a_429_raises_rate_limited_carrying_retry_after(secret):
    """
    D-45: the requirement's intent -- never discover a limit by hitting it.

    REQ-016 names Meta's `X-Business-Use-Case-Usage` header, which goes to the
    bridge and not to us. Zernio's own signalling is what remains, so it is what
    gets honoured.
    """

    def handler(request):
        return httpx.Response(
            429,
            json={"error": "rate limited"},
            headers={"Retry-After": "42", "X-RateLimit-Remaining": "0"},
        )

    with pytest.raises(RateLimited) as exc:
        client(handler=handler).get_analytics("p")
    assert exc.value.retry_after == 42.0
    assert exc.value.rate_limit.remaining == 0
    assert exc.value.status == 429


def test_the_rate_limit_budget_arrives_on_the_success_path(secret):
    """Headers read only when a call fails arrive one call too late."""

    def handler(request):
        return httpx.Response(
            200,
            json={"data": {"reach": 10}},
            headers={"X-RateLimit-Limit": "1000", "X-RateLimit-Remaining": "997"},
        )

    result = client(handler=handler).get_analytics("p")
    assert result.rate_limit.limit == 1000
    assert result.rate_limit.remaining == 997
    assert result.pending is False


def test_an_unparseable_rate_limit_header_reads_as_not_observed(secret):
    """
    `None` means "not observed", never "zero".

    A fabricated default is a number the caller cannot distinguish from an
    observation -- and `remaining=0` would make a collector back off forever on a
    header it never actually read.
    """

    def handler(request):
        return httpx.Response(
            200, json={"data": {}}, headers={"X-RateLimit-Remaining": "lots"}
        )

    assert client(handler=handler).get_analytics("p").rate_limit.remaining is None


def test_202_is_pending_and_424_is_all_platforms_failed(secret):
    """
    Two distinct typed outcomes `[CITED]`, not one generic failure.

    202 means the post exists and the numbers are not ready; 424 means every
    platform's sync failed. A collector that could not tell them apart would
    either page about an early reading or silently record nothing about a real
    failure.
    """
    pending = client(handler=lambda r: httpx.Response(202, json={"data": {}}))
    assert pending.get_analytics("p").pending is True

    failed = client(handler=lambda r: httpx.Response(424, json={"error": "all failed"}))
    with pytest.raises(AllPlatformsFailed) as exc:
        failed.get_analytics("p")
    assert exc.value.status == 424


def test_the_analytics_call_sends_the_documented_query_parameter(secret):
    seen = {}

    def handler(request):
        seen["url"] = str(request.url)
        return httpx.Response(200, json={"data": {}})

    client(handler=handler).get_analytics("zern-post-9")
    assert ANALYTICS_PATH in seen["url"]
    assert "postId=zern-post-9" in seen["url"]


def test_a_200_carrying_an_error_envelope_is_still_a_failure(secret):
    """
    The Telegram precedent, observed in Phase 1: `ok: false` inside a 200.

    Treating it as success would report a publish as delivered that never
    happened. Zernio's envelope is unknown (Open Question 7), so the net is wide
    on purpose: a false positive is a loud refusal somebody investigates, a false
    negative is a phantom publication. Those costs are not symmetric.
    """
    for body in (
        {"error": {"code": "something"}},
        {"errors": ["nope"]},
        {"ok": False, "data": {"postId": "p1"}},
        {"success": False, "data": {"postId": "p1"}},
    ):
        with pytest.raises(PlatformError) as exc:
            client(handler=lambda r, b=body: httpx.Response(200, json=b)).publish(
                1, 2, ASSET_URL, TIKTOK_POST_INFO
            )
        assert "error envelope" in str(exc.value)


def test_a_200_whose_error_key_is_empty_is_a_success(secret):
    """`error: null` on a success body must not read as a failure."""
    body = {"error": None, "data": {"postId": "p1"}}
    assert client(handler=lambda r: httpx.Response(200, json=body)).publish(
        1, 2, ASSET_URL, TIKTOK_POST_INFO
    ) == body


def test_a_publish_with_no_locatable_post_id_raises(secret):
    """
    T-02-02. "Did not raise" is not "succeeded".

    Writing `platform_post_id = None` from this body records a post that may or
    may not exist -- collapsing the ambiguity the outbox marker exists to
    preserve. It is also how the [ASSUMED] envelope announces itself if the
    assumption is wrong.
    """
    for body in ({"data": {}}, {"data": {"postId": None}}, {"result": "ok"}):
        with pytest.raises(PublishResponseUnrecognised):
            client(handler=lambda r, b=body: httpx.Response(200, json=b)).publish(
                1, 2, ASSET_URL, TIKTOK_POST_INFO
            )


def test_url_ownership_unverified_is_recognised_as_its_own_failure(secret):
    """
    02-RESEARCH Pitfall 5 / Open Question 4, made diagnosable.

    Assumption A1 predicts Zernio fetches our Supabase URL and relays it from its
    own TikTok-verified domain, which would make this impossible. A1 is an
    inference from a chunk-size coincidence, so seeing this exception IS the
    empirical answer -- and a generic `PlatformError` would bury that answer in a
    payload dump.
    """
    body = {"error": {"code": "url_ownership_unverified"}}
    with pytest.raises(UrlOwnershipUnverified) as exc:
        client(handler=lambda r: httpx.Response(400, json=body)).publish(
            1, 2, ASSET_URL, TIKTOK_POST_INFO
        )
    assert exc.value.status == 400
    assert exc.value.payload == body


def test_a_transport_failure_never_leaks_the_key(secret):
    """
    `from None`, for `notify/telegram.py`'s reason.

    The chained httpx exception holds the request -- chaining would restore
    exactly what the scrub removes.
    """

    def handler(request):
        raise httpx.ConnectError(f"boom talking to {FAKE_KEY}")

    with pytest.raises(PlatformError) as exc:
        client(handler=handler).creator_info()
    assert FAKE_KEY not in str(exc.value)
    assert exc.value.__cause__ is None


def test_a_non_json_error_body_is_scrubbed_and_truncated(secret):
    """An HTML 502 page must reach the caller as evidence, not as a log flood."""

    def handler(request):
        return httpx.Response(502, text=f"<html>{FAKE_KEY}{'x' * 5000}</html>")

    with pytest.raises(PlatformError) as exc:
        client(handler=handler).get_analytics("p")
    assert FAKE_KEY not in str(exc.value.payload)
    assert len(exc.value.payload["_raw"]) <= 500


def test_the_publish_request_never_schedules_provider_side(secret):
    """
    COVERAGE.md OPT-OUT: scheduling is ours (APScheduler + the state machine).

    A provider-side schedule would be a second source of truth for publish state,
    and a draft sends the post to a Creator Inbox instead of publishing it -- a
    publish that silently becomes a draft is a publication row describing a post
    nobody can see.

    REWRITTEN 2026-08-31 against `zernio.com/openapi.json` v1.0.4. Its previous
    assertions -- `body["draft"]`, `body["accountId"]`, `body["mediaUrl"]` --
    pinned OUR GUESS at the envelope rather than the API's actual shape, so it
    passed while every one of those keys was wrong. That is WINDOWS #18 in
    miniature: a test written against the same assumption as the code confirms
    only that the two agree.
    """
    seen = {}

    def handler(request):
        import json as _json

        seen["body"] = _json.loads(request.content)
        return httpx.Response(200, json={"post": {"_id": "p1"}})

    client(handler=handler).publish(1, 2, ASSET_URL, TIKTOK_POST_INFO)
    body = seen["body"]

    # `[VERIFIED zernio.com/openapi.json v1.0.4]` POST /v1/posts.
    assert body["isDraft"] is False
    assert body["publishNow"] is True
    assert body["platforms"] == [
        {
            "platform": "tiktok",
            "accountId": "acct-1",
            "platformSpecificData": {
                k: v for k, v in TIKTOK_POST_INFO.items() if k != "caption"
            },
        }
    ]
    assert body["mediaItems"] == [{"type": "image", "url": ASSET_URL}]
    assert "draft" not in body and "mediaUrl" not in body and "settings" not in body


def test_the_disclosure_flag_lands_where_the_api_actually_reads_it(secret):
    """
    REQ-002 on the wire. The single most important assertion in this file.

    `isAiGenerated` is a member of `InstagramPlatformData`, so the API reads it
    at `platforms[].platformSpecificData`. Before 2026-08-31 the client nested it
    under a `settings` key the API does not read, which meant it was SILENTLY
    DROPPED: the post would publish unlabelled while `publications.ai_disclosed`
    recorded True -- a REQ-002 violation the forensic log calls compliant.

    Asserted positionally, not by "is the flag somewhere in the body". A flag in
    the wrong place is indistinguishable from a flag absent, as far as Instagram
    is concerned, and that is precisely the bug this pins.
    """
    seen = {}

    def handler(request):
        import json as _json

        seen["body"] = _json.loads(request.content)
        return httpx.Response(200, json={"post": {"_id": "p1"}})

    client(platform="instagram", handler=handler, account_id="ig-1").publish(
        content_item_id=1,
        channel_id=2,
        asset_path=ASSET_URL,
        post_info={"isAiGenerated": True, "caption": "hello"},
    )
    body = seen["body"]
    assert body["platforms"][0]["platformSpecificData"]["isAiGenerated"] is True
    assert body["content"] == "hello"
    # The caption is a TOP-LEVEL field, not platform data. If it leaks into
    # platformSpecificData the API ignores it and the post publishes captionless.
    assert "caption" not in body["platforms"][0]["platformSpecificData"]


def test_the_live_client_refuses_an_unknown_platform_and_an_empty_account():
    with pytest.raises(ValueError):
        ZernioPublisher(account_id="a", platform="threads")
    with pytest.raises(ValueError):
        ZernioPublisher(account_id="   ", platform="tiktok")


def test_the_publish_envelope_is_grounded_not_placeholder():
    """
    WINDOWS #4. The fake returns the REAL PostCreateResponse, not an invention.

    Why this test exists at all: until 2026-09-02 the fake returned
    `{"data": {"postId": ...}}` — an honestly-labelled PLACEHOLDER, written when
    the envelope was unknown. That placeholder is why the 2026-08-31 defect
    survived 838 green tests. Every test using this fake exercised `data.postId`
    while production returned `post._id`; the orchestrator could not read the real
    shape and recorded a SUCCESSFUL publish as failed.

    The fake was not wrong about a detail. It was proving the wrong thing — the
    exact failure `connectors/ports.py` names in its own docstring: "a fake that
    invents its own shape proves nothing."

    So this asserts the shape AND the absence of the placeholder marker. The
    second half matters: a `_shape: PLACEHOLDER` on a transcribed envelope would
    be the inverse lie, announcing uncertainty about something now observed.
    """
    fake = FakeZernioPublisher(platform="instagram")
    body = publish(fake, caption="deadwood tips")

    # The verified envelope: PostCreateResponse wraps the record in `post`,
    # whose own id is `_id`. Confirmed against the live 201 on 2026-08-31.
    assert "post" in body, "the fake no longer returns the real wrapper"
    assert body["post"]["_id"] is not None
    assert body["message"] == "Post created successfully"

    # And NOT the invented wrapper that caused the defect.
    assert "data" not in body, (
        "the fake returned `data` — the invented wrapper production never sends, "
        "and the shape that let the 2026-08-31 extractor mismatch through"
    )
    assert "_shape" not in body, (
        "a transcribed envelope must not claim to be a PLACEHOLDER"
    )


def test_the_partial_write_envelope_is_also_the_real_shape():
    """
    T-01-13's fake failure must look like production's, or it tests nothing.

    A partial write that arrives in an invented wrapper is not a partial write
    this system will ever meet. The mode exists to prove a caller refuses a
    200-shaped body whose id is absent; that only means something if the body is
    the one a real 200 would carry.
    """
    fake = FakeZernioPublisher(platform="instagram", fail_mode="partial_write")
    body = publish(fake)

    assert "post" in body
    assert body["post"]["_id"] is None, "partial_write must null the REAL id field"
    assert "data" not in body


# ===========================================================================
# HTTP 404 is three different things (the 2026-09-06 collector defect)
# ===========================================================================
#
# `_raise_for_status` raised a generic `PlatformError` for every status >= 400
# that was not 429/424/url-ownership, so `metrics/collector.py` -- which catches
# `PlatformError` and keeps the publication in the retry set -- could not tell a
# post that no longer exists from a bad gateway. It retried both to
# `RETENTION_DAYS = 90` and paged on the way.
#
# These tests pin the CLASSIFICATION rule, and they are driven by response
# bodies rather than by the fake, on purpose. The fake's post-404 body is
# invented (`POST_UNREADABLE_PAYLOAD_PLACEHOLDER` says so in its own value), so
# a test that asserted the rule against the fake would be asserting that a guess
# maps to a branch. What is asserted here is what the rule does with the ONE
# body that was actually observed, and what it refuses to do with the rest.


def _analytics_404(body, *, platform="instagram"):
    """Build a client whose analytics call answers 404 with `body`."""

    def handler(request):
        if isinstance(body, str):
            return httpx.Response(404, text=body)
        return httpx.Response(404, json=body)

    return client(platform=platform, handler=handler)


def test_the_observed_not_routed_envelope_is_typed_as_the_path_being_gone(secret):
    """
    `[V] OBSERVED 2026-08-31]` -- the body that proved ANALYTICS_PATH was wrong.

    `/analytics/get-analytics` was tagged `[CITED]`, transcribed from a docs page
    of that name, and the live API answered exactly this (WINDOWS #18). It is a
    fact about the TRANSPORT: every publication on the path gets it, and the
    remedy is a code change, not a decision about a post.

    So it must not arrive as `PostUnreadable`. If it did, one wrong constant
    would mark every publication in the fleet `metrics_state = 'unreadable'` and
    a human would have to clear each row by hand after a one-line fix.
    """
    live = _analytics_404(
        {
            "error": "No such API endpoint: GET /analytics/get-analytics",
            "details": {"openapi": "PLACEHOLDER"},
        }
    )
    with pytest.raises(AnalyticsEndpointGone) as caught:
        live.get_analytics("some-post-id")

    assert caught.value.status == 404
    assert not isinstance(caught.value, PostUnreadable)
    # Still catchable by a caller that only knows the base class --
    # `AccountStatusUnavailable`'s fail-safe reasoning, applied here.
    assert isinstance(caught.value, PlatformError)


def test_the_not_routed_match_survives_the_method_and_path_varying(secret):
    """
    The observed message ends with `<METHOD> <path>`, which differs per call.

    Matched by prefix rather than by equality for that reason. An equality check
    would classify the one written-down body correctly and every other instance
    of the same failure as a post-level 404 -- reintroducing the defect for every
    path except the one somebody happened to record.
    """
    live = _analytics_404({"error": "No such API endpoint: GET /v1/analytics"})
    with pytest.raises(AnalyticsEndpointGone):
        live.get_analytics("some-post-id")


def test_a_404_whose_body_is_not_json_is_deliberately_left_transient(secret):
    """
    An HTML error page is not Zernio's application layer answering.

    This is the "provider outage returning 404 at the edge" case. `_parse` puts
    such a body under `_raw`, and its presence is the evidence that a CDN or an
    edge appliance answered for the origin rather than the API.

    It must stay a plain `PlatformError` and therefore stay RETRIED. The
    asymmetry is the whole design: typing this terminal would stop collecting a
    post that is still live, and REQ-016 makes an un-taken reading permanent loss
    rather than a delayed one. Wrong in this direction is worse than the defect.
    """
    live = _analytics_404("<html><head><title>404 Not Found</title></head></html>")
    with pytest.raises(PlatformError) as caught:
        live.get_analytics("some-post-id")

    assert type(caught.value) is PlatformError, (
        "an edge 404 was classified as a terminal state; a live post's metrics "
        "would stop being collected"
    )


def test_a_json_404_from_the_application_layer_is_typed_but_not_diagnosed(secret):
    """
    The residue: Zernio answered, in JSON, 404, about one postId.

    `PostUnreadable`, and the name is the assertion. The cause is UNVERIFIED --
    deleted, wrong id and a provider fault are indistinguishable in this
    response, and Zernio's answer for a deleted post has never been observed --
    so the type says what was seen and the message says what is not known.

    A type called `PostDeleted` would be an `[M]` laundered into a fact at the
    one seam this module is least entitled to make it, which is why the MESSAGE
    is asserted here and not only the class.
    """
    live = _analytics_404({"error": {"code": "not_found"}})
    with pytest.raises(PostUnreadable) as caught:
        live.get_analytics("gone-post")

    assert caught.value.status == 404
    assert "UNVERIFIED" in str(caught.value), (
        "the exception must carry the uncertainty, not just the class name -- "
        "its text is what lands on publications.metrics_state_reason and in the "
        "operator's page"
    )


def test_a_500_is_untouched_and_still_a_plain_retryable_error(secret):
    """
    The negative control. Only 404 was reclassified.

    Without this, a change that typed every 4xx/5xx terminal would pass every
    other test in this block while silently ending collection for a post whose
    provider merely had a bad minute.
    """

    def handler(request):
        return httpx.Response(500, json={"error": "internal"})

    with pytest.raises(PlatformError) as caught:
        client(handler=handler).get_analytics("p")

    assert type(caught.value) is PlatformError
    assert caught.value.status == 500


def test_a_404_carrying_url_ownership_unverified_still_wins(secret):
    """
    Ordering: the specific diagnosis beats the general classification.

    `url_ownership_unverified` is the empirical answer to 02-RESEARCH Open
    Question 4, and Assumption A1 predicts it cannot happen via the bridge.
    Typing it as an unreadable post would bury that answer in a payload dump on
    the one occasion it ever arrives.
    """
    live = _analytics_404({"error": {"code": "url_ownership_unverified"}})
    with pytest.raises(UrlOwnershipUnverified):
        live.get_analytics("p")


def test_the_fakes_two_404_knobs_raise_the_two_different_types():
    """
    The fake must keep the distinction the client just learned to make.

    A single `analytics_404` knob would reproduce inside the fake the exact
    collapse the client was fixed to stop making -- and every collector test
    built on it would then prove the collector handles "a 404" rather than
    proving it handles two different things differently.
    """
    with pytest.raises(PostUnreadable):
        FakeZernioPublisher(analytics_post_unreadable=True).get_analytics("p")

    with pytest.raises(AnalyticsEndpointGone):
        FakeZernioPublisher(analytics_endpoint_gone=True).get_analytics("p")


def test_the_fake_announces_which_404_body_is_invented_and_which_is_observed():
    """
    WINDOWS #4, applied to the two new shapes.

    The routing envelope is a TRANSCRIPTION and carries no PLACEHOLDER marker in
    the field that was transcribed; the post-404 body is INVENTED and says so in
    its own value. Claiming PLACEHOLDER on a transcribed envelope is the inverse
    lie, and the previous publish envelope proved what the forward one costs: an
    invented `{"data": {"postId": ...}}` wrapper is why the 2026-08-31 defect
    survived 838 green tests.
    """
    assert "PLACEHOLDER" in POST_UNREADABLE_PAYLOAD_PLACEHOLDER["error"], (
        "the invented post-404 body must announce that it is invented"
    )
    assert "PLACEHOLDER" not in ANALYTICS_ENDPOINT_GONE_PAYLOAD["error"], (
        "the routing envelope was OBSERVED live on 2026-08-31; marking the "
        "transcribed field PLACEHOLDER would understate what is known"
    )
    # The `details` KEY was observed (WINDOWS #16 followed that link to the API
    # index); its VALUE was never recorded, so the value must stay marked.
    assert ANALYTICS_ENDPOINT_GONE_PAYLOAD["details"]["openapi"] == "PLACEHOLDER"
