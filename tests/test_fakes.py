"""
The connector boundary: conformance, contract grounding, and the failure matrix.

The matrix is the point of this file
------------------------------------
D-09's exact words: "A fake that only does the happy path makes the invariant
tests decorative." The way that failure actually happens is not that someone
writes a happy-path-only fake on purpose -- it is that one fake gets all four
modes, three others get whichever mode their first test needed, and nothing ever
says so. So the coverage here is a PARAMETRIZED PRODUCT: every fake x every
FailMode, generated from `FAIL_MODES` (which is derived from the `FailMode`
Literal itself, not retyped). Adding a fifth mode to the Literal without
implementing it anywhere becomes twelve failing tests at the next run, and
adding a fake without registering it here is caught by
`test_every_fake_in_the_package_is_in_the_matrix`.

No database, no network, no credentials. This is the one test module in the
phase that could run on a machine with nothing configured -- which is itself the
argument for the boundary existing.
"""

from __future__ import annotations

import inspect

import pytest

from connectors.fakes import (
    FakeCreativeCenter,
    FakeGenerationBackend,
    FakeHiggsfieldCLI,
    FakeNotificationPort,
    FakeResearchBackend,
    FakeTikTokPublisher,
    FakeInstagramGraph,
    FakeYouTube,
    FakeZernioPublisher,
    get_tiktok_publisher,
)
from connectors.fakes.fake_tiktok import ADAPTERS, POST_INFO_FIELDS, PRIVACY_LEVELS
from connectors.ports import (
    FAIL_MODES,
    GenerationPort,
    NotificationPort,
    PlatformError,
    PublisherPort,
    ResearchPort,
)

RAISING_MODES = ("timeout", "4xx", "network_reset")
EXPECTED_EXCEPTION = {
    "timeout": TimeoutError,
    "4xx": PlatformError,
    "network_reset": ConnectionResetError,
}


# ---------------------------------------------------------------------------
# The matrix registry.
#
# `primary` is the call whose response carries the id that `partial_write`
# nulls. `id_path` locates that id in the response so the partial-write
# assertion is written once rather than four times.
# ---------------------------------------------------------------------------


def _tiktok_primary(fake):
    # creator_info is a MANDATORY pre-publish step (SPIKE-002 `[V]`), and the
    # fake enforces it. Under a raising fail_mode this call raises too -- which
    # is the correct model of a platform that is down for every endpoint, not
    # just the interesting one -- so the failure is swallowed here and asserted
    # on `publish` below, keeping every row of the matrix a single assertion.
    try:
        fake.creator_info()
    except (TimeoutError, ConnectionResetError, PlatformError):
        pass
    return fake.publish(
        content_item_id=1,
        channel_id=2,
        asset_path="clip.mp4",
        post_info=fake.build_post_info("t"),
    )


def _zernio_primary(fake):
    # The default instance is an INSTAGRAM one, whose `creator_info` raises
    # AccountStatusUnavailable by design -- Zernio documents no account-status
    # endpoint for Instagram or Facebook, and COVERAGE.md records that absence
    # rather than letting the fake invent a body. Under a raising fail_mode the
    # same call raises the configured error instead. Both are swallowed here so
    # every row of the matrix stays a single assertion on `publish`.
    try:
        fake.creator_info()
    except (TimeoutError, ConnectionResetError, PlatformError):
        pass
    return fake.publish(
        content_item_id=1,
        channel_id=2,
        asset_path="https://example.invalid/asset.jpg",
        # `isAiGenerated` is Zernio's Instagram disclosure field [CITED:
        # docs.zernio.com/platforms/instagram]. `publish` refuses without it --
        # REQ-002 is re-checked at the boundary, not trusted from the guard.
        post_info={"isAiGenerated": True},
    )


FAKES = {
    "FakeTikTokPublisher": {
        "factory": FakeTikTokPublisher,
        "port": PublisherPort,
        "primary": _tiktok_primary,
        "id_path": ("data", "publish_id"),
    },
    "FakeZernioPublisher": {
        "factory": FakeZernioPublisher,
        "port": PublisherPort,
        "primary": _zernio_primary,
        # GROUNDED 2026-09-02 (WINDOWS #4): the fake returns the real
        # PostCreateResponse now, verified against the live 201.
        "id_path": ("post", "_id"),
    },
    "fake_generation": {
        "factory": FakeGenerationBackend,
        "port": GenerationPort,
        "primary": lambda fake: fake.submit({"prompt": "a placeholder request"}),
        "id_path": ("data", "job_id"),
    },
    "FakeHiggsfieldCLI": {
        "factory": FakeHiggsfieldCLI,
        "port": GenerationPort,
        "primary": lambda fake: fake.submit(
            {"job_type": "text2image_soul_v2", "prompt": "a card table still life"}
        ),
        # GROUNDED 2026-09-03 (03-01's live tracer): `generate create --json`
        # prints a JSON ARRAY OF BARE ID STRINGS, and the adapter normalizes it
        # to a flat `{"job_id", "job_ids", "raw"}`. The id path is one level
        # deep because the adapter's envelope is flat -- unlike the placeholder
        # `fake_generation` above, whose `data` wrapper was invented before any
        # provider had been measured.
        "id_path": ("job_id",),
    },
    "FakeCreativeCenter": {
        "factory": FakeCreativeCenter,
        "port": ResearchPort,
        "primary": lambda fake: fake.fetch({"timeRange": 30, "countryCode": "US"}),
        # GROUNDED 2026-09-04 (04-01's live capture): every envelope this fake
        # emits is loaded from tests/fixtures/research/creative_center/.
        #
        # `result_count` rather than an id, because a read-only source has no
        # id to null. The honest analogue of "a 200 with the id missing" here is
        # "a 200 with the RESULT SET missing" -- and unlike the invented
        # `data.query_id` in `fake_research` below, that shape was measured: it
        # is verbatim what the live surface returns for an unrecognised country
        # code, `items: []` with `BaseResp.StatusCode: 0`.
        "id_path": ("result_count",),
    },
    "FakeInstagramGraph": {
        "factory": FakeInstagramGraph,
        "port": ResearchPort,
        "primary": lambda fake: fake.fetch({"username": "ginrummystars"}),
        # DOC-GROUNDED 2026-09-16, the same weaker claim FakeYouTube makes and
        # for the same reason: composed from Meta's published
        # `business_discovery` field set, not captured off the wire, because no
        # token is stored on this machine yet.
        #
        # `result_count` rather than an id, for FakeCreativeCenter's reason --
        # a read-only source has no id to null. The `partial_write` body is an
        # ACCOUNT THAT RESOLVES AND THEN HAS NOTHING: HTTP 200 with
        # `media.data: []`, which is what this edge returns for a business
        # account that has posted nothing, and also what it would return if the
        # edge quietly changed shape. The ingest treats those as the same
        # LOUD outcome rather than as normal.
        "id_path": ("result_count",),
    },
    "FakeYouTube": {
        "factory": FakeYouTube,
        "port": ResearchPort,
        "primary": lambda fake: fake.fetch({"forHandle": "@googledevelopers"}),
        # DOC-GROUNDED 2026-09-04, and the weaker claim is stated rather than
        # blurred: these envelopes are copied from Google's published
        # `channels.list` / `playlistItems.list` / `videos.list` references, not
        # captured off the wire, because no API key exists on this machine yet.
        #
        # `result_count` rather than an id, for FakeCreativeCenter's reason -- a
        # read-only source has no id to null. The `partial_write` body here is a
        # CHANNEL THAT RESOLVES AND THEN HAS NOTHING: HTTP 200, `items: []` on
        # the uploads playlist, which is what a channel with no uploads actually
        # returns.
        "id_path": ("result_count",),
    },
    "fake_research": {
        "factory": FakeResearchBackend,
        "port": ResearchPort,
        "primary": lambda fake: fake.fetch({"topic": "placeholder"}),
        "id_path": ("data", "query_id"),
    },
    "fake_notification": {
        "factory": FakeNotificationPort,
        "port": NotificationPort,
        "primary": lambda fake: fake.request_approval("approve this?", 7),
        "id_path": ("result", "message_id"),
    },
}


def _dig(payload, path):
    for key in path:
        payload = payload[key]
    return payload


# ---------------------------------------------------------------------------
# Structural conformance (D-07, D-10)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(FAKES))
def test_each_fake_satisfies_its_port(name):
    spec = FAKES[name]
    assert isinstance(spec["factory"](), spec["port"])


@pytest.mark.parametrize("name", sorted(FAKES))
def test_conformance_is_more_than_method_names(name):
    """
    `@runtime_checkable` checks that the METHOD NAMES exist and nothing else --
    signatures are not verified, so an isinstance pass alone would happily
    accept `publish(self)`. D-10 requires that swapping a fake for a live
    adapter is a transport change and nothing else, which is a claim about
    signatures. So they are compared explicitly.
    """
    spec = FAKES[name]
    fake = spec["factory"]()
    for method_name in spec["port"].__protocol_attrs__:
        port_sig = inspect.signature(getattr(spec["port"], method_name))
        fake_sig = inspect.signature(getattr(fake, method_name))
        assert list(fake_sig.parameters) == [
            p for p in port_sig.parameters if p != "self"
        ], f"{name}.{method_name} signature diverges from its port"


def test_every_fake_in_the_package_is_in_the_matrix():
    """
    The guard on the guard. A fake added to the package but not to `FAKES`
    would be untested by every parametrized test above and below, and nothing
    else would notice.
    """
    import connectors.fakes as pkg
    from connectors.fakes.base import FakeAdapterBase

    exported = {
        getattr(pkg, n)
        for n in pkg.__all__
        if isinstance(getattr(pkg, n), type)
        and issubclass(getattr(pkg, n), FakeAdapterBase)
        and getattr(pkg, n) is not FakeAdapterBase
    }
    registered = {spec["factory"] for spec in FAKES.values()}
    assert exported == registered, (
        "fake(s) in connectors.fakes missing from the test matrix: "
        f"{sorted(c.__name__ for c in exported - registered)}"
    )


# ---------------------------------------------------------------------------
# THE MATRIX: every fake x every fail mode (D-09)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("name", sorted(FAKES))
@pytest.mark.parametrize("fail_mode", sorted(FAIL_MODES))
def test_every_fake_honours_every_fail_mode(name, fail_mode):
    spec = FAKES[name]
    fake = spec["factory"](fail_mode=fail_mode)

    if fail_mode in RAISING_MODES:
        with pytest.raises(EXPECTED_EXCEPTION[fail_mode]):
            spec["primary"](fake)
        return

    response = spec["primary"](fake)

    if fail_mode == "partial_write":
        # A 200-shaped body with the id missing. No exception at all -- which is
        # what makes it the dangerous one (threat T-01-13).
        assert _dig(response, spec["id_path"]) is None, (
            f"{name} partial_write returned a usable id; the mode is a no-op"
        )
    else:
        assert _dig(response, spec["id_path"]) is not None


@pytest.mark.parametrize("name", sorted(FAKES))
@pytest.mark.parametrize("fail_mode", sorted(RAISING_MODES))
def test_the_4xx_mode_carries_a_platform_error_body(name, fail_mode):
    """
    `4xx` raises a TYPED error carrying the platform's own body, not a bare
    RuntimeError with a message. A caller deciding retry-or-dead-letter needs
    the payload; forcing it to parse a message string is how a reworded string
    becomes an incident.
    """
    spec = FAKES[name]
    fake = spec["factory"](fail_mode=fail_mode)
    with pytest.raises(EXPECTED_EXCEPTION[fail_mode]) as exc:
        spec["primary"](fake)
    if fail_mode == "4xx":
        assert isinstance(exc.value, PlatformError)
        assert exc.value.payload, f"{name} raised a 4xx with an empty payload"


@pytest.mark.parametrize("name", sorted(FAKES))
@pytest.mark.parametrize("fail_mode", sorted(FAIL_MODES))
def test_a_failed_call_is_still_a_recorded_call(name, fail_mode):
    """
    A timed-out request is one the platform may well have processed. A fake that
    only recorded successes would model a world where failures have no side
    effects -- the exact false assumption the outbox primitive exists to defend
    against.
    """
    spec = FAKES[name]
    fake = spec["factory"](fail_mode=fail_mode)
    try:
        spec["primary"](fake)
    except (TimeoutError, ConnectionResetError, PlatformError):
        pass
    assert fake.calls, f"{name} recorded nothing under fail_mode={fail_mode}"


@pytest.mark.parametrize("name", sorted(FAKES))
def test_an_unknown_fail_mode_is_refused_at_construction(name):
    """A typo'd mode must not silently produce a fake that never fails."""
    with pytest.raises(ValueError):
        FAKES[name]["factory"](fail_mode="timout")


@pytest.mark.parametrize("name", sorted(FAKES))
def test_failure_behaviour_is_a_constructor_argument(name):
    """
    D-09, stated as a signature property: `fail_mode` is accepted by __init__.
    SPIKE-002's lesson is that a mock whose behaviour is hardcoded agrees with
    whatever design it was written alongside.
    """
    params = inspect.signature(FAKES[name]["factory"].__init__).parameters
    assert "fail_mode" in params
    assert params["fail_mode"].default == "none"


# ---------------------------------------------------------------------------
# page() -- the one method with no id-bearing body
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("fail_mode", sorted(RAISING_MODES))
def test_a_page_that_cannot_be_delivered_raises(fail_mode):
    """
    The caller is already in a failure path. A silently dropped page is how a
    3am outage becomes a 9am discovery, so `page` is not exempted from the
    raising modes just because it returns None.
    """
    pager = FakeNotificationPort(fail_mode=fail_mode)
    with pytest.raises(EXPECTED_EXCEPTION[fail_mode]):
        pager.page("stage failed", "generation timed out", run_id=4)
    assert pager.pages, "the attempt itself must still be recorded"


def test_page_records_enough_to_assert_on_and_returns_nothing():
    """Plan 01-06's alert tests consume `pages`; a counter would not do."""
    pager = FakeNotificationPort()
    assert pager.page("title", "body", run_id=1, stage="generate") is None
    assert pager.pages == [
        {"title": "title", "body": "body", "meta": {"run_id": 1, "stage": "generate"}}
    ]


def test_page_under_partial_write_still_records_and_does_not_raise():
    """
    The one asymmetry in the matrix, asserted rather than left implicit: there
    is no id-bearing body for `partial_write` to corrupt, so the mode degrades
    to a normal send here. `request_approval`, which does return an id, carries
    the partial-write assertion for this fake in the matrix above.
    """
    pager = FakeNotificationPort(fail_mode="partial_write")
    assert pager.page("title", "body") is None
    assert len(pager.pages) == 1


def test_the_approval_request_carries_the_researched_callback_encoding():
    """
    `[E]` RESEARCH §7 builds `callback_data` as `approve:{content_item_id}` /
    `reject:{content_item_id}` and the poll loop parses that. The fake records
    the same body, so the encoding can be asserted without a bot token.
    """
    pager = FakeNotificationPort()
    response = pager.request_approval("ship it?", 42)
    buttons = response["request"]["reply_markup"]["inline_keyboard"][0]
    assert [b["callback_data"] for b in buttons] == ["approve:42", "reject:42"]
    assert [b["text"] for b in buttons] == ["Approve", "Reject"]


# ---------------------------------------------------------------------------
# TikTok: contract grounding (D-08) and the adapter triple (D-11)
# ---------------------------------------------------------------------------


def test_the_publish_response_uses_the_transcribed_publish_id_shape():
    fake = FakeTikTokPublisher()
    fake.creator_info()
    response = fake.publish(1, 2, "clip.mp4", fake.build_post_info("t"))
    assert "publish_id" in response["data"], response


def test_creator_info_offers_the_transcribed_privacy_level_enum():
    """
    `[V]` The four values are transcribed from the live docs in the SPIKE-002
    README. They are asserted here so a later edit that "tidies" them into
    lowercase or invents a fifth breaks a test rather than the live call.
    """
    fake = FakeTikTokPublisher()
    assert fake.creator_info()["data"]["privacy_level_options"] == [
        "PUBLIC_TO_EVERYONE",
        "MUTUAL_FOLLOW_FRIENDS",
        "FOLLOWER_OF_CREATOR",
        "SELF_ONLY",
    ]


def test_publish_refuses_before_the_mandatory_creator_info_query():
    """
    `[V]` SPIKE-002: creator_info/query is mandatory before a direct post, per
    TikTok's UX guidelines. A fake that merely OFFERS the method would let Phase
    2 write a publish path that skips it and discover the rule during app audit.
    """
    fake = FakeTikTokPublisher()
    with pytest.raises(PlatformError) as exc:
        fake.publish(1, 2, "clip.mp4", fake.build_post_info("t"))
    assert "creator_info" in str(exc.value)


def test_post_info_carries_every_transcribed_field_and_discloses_ai():
    """
    `[V]` The nine post_info keys are transcribed. `is_aigc` is the AI-
    disclosure field REQ-002 requires, and it defaults to True: a default of
    False would make the invariant something each caller has to remember.
    """
    fake = FakeTikTokPublisher()
    post_info = fake.build_post_info(title="a placeholder title")
    assert set(post_info) == set(POST_INFO_FIELDS)
    assert post_info["is_aigc"] is True
    assert post_info["privacy_level"] == "SELF_ONLY"


def test_the_ai_disclosure_flag_cannot_be_turned_off(): 
    """
    REQ-002 is an invariant, not a default.

    `build_post_info` defaults `is_aigc` to True precisely so no caller has to
    remember it -- but it also took `**overrides`, which let a caller pass
    `is_aigc=False` and get it, silently, defeating the default's whole reason
    for existing. Refused rather than ignored: a caller who believes they turned
    disclosure off must find out that they did not.

    Non-disclosure is the ONLY documented distribution penalty in this space
    `[V]`. Nothing penalizes content for BEING AI-generated; TikTok penalizes
    hiding it. So this is not caution -- turning it off is the strictly worse
    option on the platform's own terms.
    """
    fake = FakeTikTokPublisher()

    for attempt in (False, None, 0, "false"):
        with pytest.raises(PlatformError) as exc:
            fake.build_post_info("t", is_aigc=attempt)
        assert "is_aigc" in str(exc.value)

    # Passing it explicitly True is fine -- the guard rejects disabling it, not
    # stating it.
    assert fake.build_post_info("t", is_aigc=True)["is_aigc"] is True


def test_publish_refuses_a_post_info_that_does_not_disclose():
    """
    The check that survives a caller who skips the helper.

    `build_post_info` is the convenient path, not the only one -- a caller may
    assemble the dict by hand, and Phase 2's live adapter crosses this same
    boundary. So `publish` re-checks rather than trusting its input, which is
    where the guard has to be if it is to mean anything for an adapter that was
    written without reading the helper.
    """
    fake = FakeTikTokPublisher()
    fake.creator_info()

    hand_rolled = dict(fake.build_post_info("t"))
    hand_rolled["is_aigc"] = False
    with pytest.raises(PlatformError) as exc:
        fake.publish(1, 2, "clip.mp4", hand_rolled)
    assert "is_aigc" in str(exc.value)

    del hand_rolled["is_aigc"]
    with pytest.raises(PlatformError):
        fake.publish(1, 2, "clip.mp4", hand_rolled)


def test_post_info_is_on_the_port_contract_not_just_the_fake():
    """
    The structural half of REQ-002.

    A guard that lives only in the fake protects nothing: Phase 2's live adapter
    is typed against `PublisherPort`, and while `publish` had no `post_info`
    parameter that adapter could have been written, type-checked and reviewed
    without the disclosure field ever appearing in it. Same argument the module
    docstring already makes for `creator_info` being a port method.
    """
    port_params = list(inspect.signature(PublisherPort.publish).parameters)
    assert "post_info" in port_params, (
        "REQ-002's disclosure field is absent from the port contract, so an "
        "adapter can satisfy the Protocol while never disclosing"
    )


def test_an_invalid_privacy_level_is_rejected_by_the_fake():
    fake = FakeTikTokPublisher()
    with pytest.raises(PlatformError):
        fake.build_post_info(title="t", privacy_level="PUBLIC")
    assert "PUBLIC" not in PRIVACY_LEVELS


@pytest.mark.parametrize("adapter", ADAPTERS)
def test_all_three_adapter_labels_return_a_fake(adapter):
    """
    D-11: `api`, `bridge` and `browser` are all still possible and Phase 1
    commits to none. Returning the same fake for all three is the honest
    encoding of an open decision.
    """
    publisher = get_tiktok_publisher(adapter=adapter)
    assert isinstance(publisher, FakeTikTokPublisher)
    assert isinstance(publisher, PublisherPort)
    assert publisher.adapter == adapter


def test_the_adapter_labels_are_exactly_the_three_that_are_open():
    assert ADAPTERS == ("api", "bridge", "browser")


def test_an_unknown_adapter_label_raises_rather_than_defaulting():
    """
    A silent default would let a config typo pick a transport nobody intended.
    For `browser` versus `api` that is a REQ-013 identity-isolation difference,
    not a shrug.
    """
    with pytest.raises(ValueError):
        get_tiktok_publisher(adapter="playwright")


def test_the_factory_forwards_the_fail_mode():
    fake = get_tiktok_publisher(adapter="bridge", fail_mode="timeout")
    with pytest.raises(TimeoutError):
        fake.creator_info()


# ---------------------------------------------------------------------------
# Provenance discipline (D-08, CLAUDE.md evidence rules)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "call",
    [
        lambda: FakeGenerationBackend().submit({"prompt": "x"}),
        lambda: FakeResearchBackend().fetch({"topic": "x"}),
        # Zernio's PUBLISH envelope was removed from this list on 2026-09-02:
        # it is no longer untranscribed. It was confirmed against the live 201
        # on 2026-08-31 and the fake now returns the real shape, so claiming
        # PLACEHOLDER would be the inverse lie — announcing uncertainty about
        # something now observed. See test_the_publish_envelope_is_grounded.
        #
        # creator-info STAYS: its wrapper is still untranscribed.
        lambda: FakeZernioPublisher(platform="tiktok").creator_info(),
    ],
)
def test_untranscribed_shapes_announce_themselves_as_placeholders(call):
    """
    Higgsfield's shapes arrive with SPIKE-001; no research source is chosen yet.
    Until then these responses carry `_shape: PLACEHOLDER` in the payload, so a
    caller that ends up depending on the keys finds the marker in its own logs
    instead of discovering the mismatch against a live endpoint. Fabricating
    plausible precision is the specific failure D-08 and CLAUDE.md's `[M]` rule
    forbid.
    """
    assert call()["_shape"] == "PLACEHOLDER"


def test_no_fake_is_reachable_from_the_connectors_package_root():
    """
    T-01-16: a fake leaking into a production path. While no live adapter
    exists, the only available mitigation is that the word "fakes" appears in
    the import line of anything using one -- so `connectors/__init__.py`
    exports ports and nothing else.
    """
    import connectors
    from connectors.fakes.base import FakeAdapterBase

    leaked = [
        name
        for name in connectors.__all__
        if isinstance(getattr(connectors, name), type)
        and issubclass(getattr(connectors, name), FakeAdapterBase)
    ]
    assert not leaked, f"fake(s) exported from connectors/__init__.py: {leaked}"
    assert not hasattr(connectors, "get_tiktok_publisher")
