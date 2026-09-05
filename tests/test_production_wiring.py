"""
The wiring itself, pinned. Every test here drives `ops.submit.run_submit`.

Why this file exists at all
---------------------------
`connectors/payload_builders.py` was built and unit-tested in plan 02-03, and
nothing on the real publish entry point called it. REQ-002 and REQ-032 survived
that gap because `publish/guard.py` re-checks disclosure and `privacy_level`
directly against whatever `post_info` it is handed. **REQ-029 did not.** Facebook
link-post rejection lives ONLY inside `build_facebook_post_info`, so an entry
point that assembled its own dict left "never a Facebook link post" with no
enforcement anywhere -- and the gap was invisible twice over: the builder's own
unit tests stayed green, and a live smoke never reached it because Facebook is
refused earlier on the disclosure probe.

So the bar these tests have to clear is not "the builders are exercised". It is
"a test FAILS if the wiring is removed". Every test below drives the production
function and asserts against what the ADAPTER received, not against what a
builder returns when called directly. A builder-only test cannot distinguish a
wired path from an unwired one; these can.

The same gap class had a second instance -- the per-account adapter factory,
declared as a link by earlier plans and implemented by no task -- and it is
pinned here the same way, by spying on the constructor as resolved by
`ops.submit` and driving `run_submit` with no adapters injected.

Mutation-verified: the mutations confirmed to turn each pin red are recorded in
this plan's SUMMARY. A regression test that has never failed is a guess.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

import ops.submit as submit_module
import publish.upload as upload_module
from connectors.fakes.fake_zernio import FakeZernioPublisher
from connectors.payload_builders import INSTAGRAM_FIELDS, TIKTOK_FIELDS
from db.outbox import pending_intents
from ops.record_probe import record_probe
from ops.submit import (
    AccountNotConfigured,
    UnconfiguredAccount,
    production_adapters,
    run_submit,
)
from publish.guard import DISCLOSURE_FIELDS
from publish.orchestrator import KIND

from tests.conftest import SEEDED_ATTRIBUTES
from tests.test_publish_idempotency import (  # reuse 02-01's proven doubles
    ApprovalNotifier,
    RecordingUpload,
    adapter_factory,
    _publications,
    _seed_asset,
    _seed_channel,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent


# ---------------------------------------------------------------------------
# Fixtures -- raw SQL seeding, the established convention
# ---------------------------------------------------------------------------


@pytest.fixture()
def wired(clean_b5_tables, clean_capability_probes):
    """
    One asset with an Instagram, a TikTok and a Facebook channel.

    `clean_capability_probes` is required by every test here, not only the probe
    one: a real probe row the operator recorded would otherwise silently lift the
    gate a refusal test is asserting, and the test would pass for a reason that
    has nothing to do with the code.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    return conn, asset_id, {
        "instagram": _seed_channel(
            conn, asset_id, "@wired_ig", platform="instagram", account="zernio-ig"
        ),
        "tiktok": _seed_channel(
            conn, asset_id, "@wired_tt", platform="tiktok", account="zernio-tt"
        ),
        "facebook": _seed_channel(
            conn, asset_id, "@wired_fb", platform="facebook", account="zernio-fb"
        ),
    }


def _submit(conn, *, handles, adapters=None, notifier=None, upload=None, **kw):
    """
    Drive the REAL entry point.

    `adapters=None` and `upload=None` are passed through as absent rather than
    substituted, so a caller who omits them exercises the PRODUCTION defaults --
    which is the only way the default wiring can be under test at all.
    """
    kwargs = dict(
        asset_slug="tracer-asset",
        file_path=r"C:\clips\tracer.jpg",
        kind="image",
        caption="a hand-written tracer post",
        channel_handles=list(handles),
        # REQ-021 (plan 05-03): required on `run_submit`. Every test in this
        # file is about the production WIRING rather than about attribute
        # tagging, so the shared constructed set from conftest is supplied here
        # once instead of in each caller.
        attributes=SEEDED_ATTRIBUTES,
        notifier=notifier or ApprovalNotifier(),
    )
    if adapters is not None:
        kwargs["adapter_for"] = adapter_factory(adapters)
    if upload is not None:
        kwargs["upload"] = upload
    kwargs.update(kw)
    return run_submit(conn, **kwargs)


def _adapter_post_info(fake, content_item_id, channel_id):
    """The post_info the adapter was actually handed, or None if never called."""
    for call in fake.calls:
        if (
            call["method"] == "publish"
            and call["content_item_id"] == content_item_id
            and call["channel_id"] == channel_id
        ):
            return call["post_info"]
    return None


# ===========================================================================
# TASK 1 -- the builders are the production path's only construction site
# ===========================================================================


def test_submit_path_calls_builder_per_platform(wired, monkeypatch):
    """
    THE pin. The builder is called ON THE REAL PATH, and its output is what ships.

    Two assertions, and the second is the one that makes this more than a
    coverage check: the object the fake adapter received must BE the spy's
    return value, by identity. A path that called the builder and then published
    something else would satisfy "the builder was called" and would be exactly
    as broken as not calling it.

    The spy patches the name AS RESOLVED BY `ops.submit`, not the definition in
    `connectors.payload_builders`. Patching the definition would keep passing if
    `ops/submit.py` stopped importing it.
    """
    conn, _asset_id, channels = wired
    channel_id = channels["instagram"]
    fake = FakeZernioPublisher(platform="instagram")

    seen: list[dict] = []
    real = submit_module.build_instagram_post_info

    def spy(**kwargs):
        built = real(**kwargs)
        seen.append(built)
        return built

    monkeypatch.setattr(submit_module, "build_instagram_post_info", spy)

    result = _submit(
        conn, handles=("@wired_ig",), adapters={channel_id: fake}, upload=RecordingUpload()
    )

    assert len(seen) == 1, "the production path did not call the Instagram builder"
    shipped = _adapter_post_info(fake, result.content_item_id, channel_id)
    assert shipped is seen[0], (
        "the adapter received a payload the builder did not produce -- the "
        "builder was called and its output discarded"
    )
    assert shipped[DISCLOSURE_FIELDS["instagram"]] is True
    assert [r.status for r in result.results] == ["published"]


def test_facebook_link_post_refused_on_production_path(wired):
    """
    REQ-029, enforced on the path that publishes. This is the blocker's closure.

    A link post is refused at BUILD time -- before approval, before the intent
    marker, before the upload, before any adapter call -- so the refusal costs
    nothing and leaves nothing. The assertions are all about absence, because
    "refused" and "refused after putting the asset in a public bucket" are
    different outcomes and only one of them is what REQ-029 asks for.

    Note the operator is never paged either. Asking a human to approve a post
    that cannot be built is asking them to authorise something that will not
    happen, and a habit of approving no-ops is how a real approval stops being
    read.
    """
    conn, _asset_id, channels = wired
    channel_id = channels["facebook"]
    fake = FakeZernioPublisher(platform="facebook")
    notifier = ApprovalNotifier()
    upload = RecordingUpload()

    result = _submit(
        conn,
        handles=("@wired_fb",),
        adapters={channel_id: fake},
        notifier=notifier,
        upload=upload,
        media_items=[{"type": "link", "url": "https://example.invalid/article"}],
    )

    assert [r.status for r in result.results] == ["refused"]
    assert result.results[0].reason == "payload_refused"
    assert "REQ-029" in result.results[0].error

    # Zero side effects, in every direction one could leak.
    assert result.approval is None
    assert notifier.requests == [], "the operator was paged about an unbuildable post"
    assert fake.calls == [], "a refused link post reached the adapter"
    assert upload.calls == [], "the asset was uploaded before the refusal"
    assert pending_intents(conn, KIND) == []
    assert _publications(conn, result.content_item_id) == []

    status = conn.execute(
        "SELECT status FROM content_items WHERE id = %s", (result.content_item_id,)
    ).fetchone()[0]
    assert status == "refused"

    refused = conn.execute(
        "SELECT detail FROM events WHERE category = %s ORDER BY id",
        ("publish.refused",),
    ).fetchall()
    assert refused[-1][0]["reason"] == "payload_refused"


def test_probe_booleans_flow_from_db(wired):
    """
    REQ-032/D-32 both directions, DB-driven, through the production entry point.

    The point is not that a probe row lifts a gate -- `tests/test_visibility_
    probe.py` already proves that against the guard. It is that the BUILDER's
    probe argument comes from the same row, read at submit time, so the two
    enforcement points cannot disagree. Before the row the builder refuses;
    after it, the builder builds AND the guard agrees, in one call, with no
    restart and no config change.
    """
    conn, _asset_id, channels = wired
    channel_id = channels["tiktok"]

    # -- direction 1: no probe row, so PUBLIC_TO_EVERYONE is unbuildable -----
    refused_fake = FakeZernioPublisher(platform="tiktok")
    upload = RecordingUpload()
    refused = _submit(
        conn,
        handles=("@wired_tt",),
        adapters={channel_id: refused_fake},
        upload=upload,
        kind="video",
        privacy_level="PUBLIC_TO_EVERYONE",
    )
    assert [r.status for r in refused.results] == ["refused"]
    assert "public_visibility" in refused.results[0].error
    assert refused_fake.calls == []
    assert upload.calls == []

    # -- the operator records what they observed -----------------------------
    _row, inserted = record_probe(
        conn,
        platform="tiktok",
        capability="public_visibility",
        evidence=(
            "test fixture: stands in for a post opened in a logged-out private "
            "window and seen playing"
        ),
    )
    assert inserted

    # -- direction 2: the same submit now builds, and the guard agrees -------
    allowed_fake = FakeZernioPublisher(platform="tiktok")
    allowed = _submit(
        conn,
        handles=("@wired_tt",),
        adapters={channel_id: allowed_fake},
        upload=RecordingUpload(),
        kind="video",
        privacy_level="PUBLIC_TO_EVERYONE",
    )
    assert [r.status for r in allowed.results] == ["published"]

    shipped = _adapter_post_info(allowed_fake, allowed.content_item_id, channel_id)
    assert shipped["privacy_level"] == "PUBLIC_TO_EVERYONE"
    assert shipped[DISCLOSURE_FIELDS["tiktok"]] is True

    rows = _publications(conn, allowed.content_item_id)
    assert len(rows) == 1 and rows[0]["status"] == "published"


def test_a_sibling_channel_is_unaffected_by_a_refusal(wired):
    """
    D-40. A channel refused at build time does not take its siblings down.

    The refusal happens before approval, so the operator is asked about the
    channels that CAN publish and the refused one is reported alongside. An
    all-or-nothing failure here would mean one misconfigured platform blocks
    every other platform's post, which is the opposite of what independent acts
    are for.
    """
    conn, _asset_id, channels = wired
    ig, fb = channels["instagram"], channels["facebook"]
    ig_fake = FakeZernioPublisher(platform="instagram")
    fb_fake = FakeZernioPublisher(platform="facebook")

    result = _submit(
        conn,
        handles=("@wired_ig", "@wired_fb"),
        adapters={ig: ig_fake, fb: fb_fake},
        upload=RecordingUpload(),
    )

    # Facebook is refused for lack of an ai_disclosure probe row (REQ-002), and
    # Instagram publishes anyway. Results come back in the requested order.
    assert [r.channel_id for r in result.results] == [ig, fb]
    assert [r.status for r in result.results] == ["published", "refused"]
    assert fb_fake.calls == []
    assert ig_fake.publish_call_count(result.content_item_id, ig) == 1


def test_ops_submit_builds_no_post_info_dict_of_its_own(wired):
    """
    The prohibition, asserted against the source rather than trusted.

    A runtime test cannot see a hand-assembled dict on a branch it did not take;
    only the source can. The forbidden key set is DERIVED from the modules on
    disk -- `publish.guard.DISCLOSURE_FIELDS` plus the builders' own field
    tuples -- rather than typed out here, because this phase has twice been bitten
    by an inclusion list maintained from memory that quietly stopped covering
    new code. Add a field to a builder and this scanner covers it the same day.
    """
    forbidden = {field.split(".")[0] for field in DISCLOSURE_FIELDS.values()}
    forbidden |= set(TIKTOK_FIELDS) | set(INSTAGRAM_FIELDS)
    assert len(forbidden) > 10, "the forbidden key set was derived empty -- no teeth"

    def payload_dict_literals(source: str) -> list[int]:
        tree = ast.parse(source)
        return [
            node.lineno
            for node in ast.walk(tree)
            if isinstance(node, ast.Dict)
            and any(
                isinstance(k, ast.Constant) and k.value in forbidden for k in node.keys
            )
        ]

    source = (REPO_ROOT / "ops" / "submit.py").read_text(encoding="utf-8")
    offenders = payload_dict_literals(source)
    assert offenders == [], (
        f"ops/submit.py assembles a post_info-shaped dict at line(s) {offenders}. "
        f"connectors/payload_builders.py is the single construction site -- a "
        f"hand-built payload is the bypass that left REQ-029 unenforced."
    )

    # Negative control: the scanner finds one when there is one.
    assert payload_dict_literals(
        "def sneak():\n    return {'isAiGenerated': True, 'link': 'x'}\n"
    ) == [2]


# ===========================================================================
# TASK 2's wiring half -- upload_asset is the production default
# ===========================================================================


def test_production_default_upload_is_upload_asset(wired, monkeypatch):
    """
    Omitting `upload` must resolve to `publish.upload.upload_asset`, not to nothing.

    Asserted two ways, because each alone is weak. The IDENTITY check proves the
    name `ops.submit` resolves is the real function and not a local re-definition;
    the BEHAVIOURAL check drives `run_submit` with no upload injected and proves
    the default is what the publish path actually calls. Delete the default
    wiring and the second fails even while `tests/test_upload_step.py` stays
    entirely green -- which is the whole failure mode this plan exists to close.
    """
    assert submit_module.upload_asset is upload_module.upload_asset

    conn, _asset_id, channels = wired
    channel_id = channels["instagram"]
    fake = FakeZernioPublisher(platform="instagram")

    calls: list[tuple] = []

    def recording_upload(content_uuid, asset_path, *args, **kwargs):
        calls.append((content_uuid, asset_path))
        return f"https://stub.invalid/content-assets/{content_uuid}"

    monkeypatch.setattr(submit_module, "upload_asset", recording_upload)

    result = _submit(conn, handles=("@wired_ig",), adapters={channel_id: fake})

    assert calls == [(result.content_uuid, r"C:\clips\tracer.jpg")], (
        "run_submit did not fall back to ops.submit.upload_asset when no upload "
        "was injected"
    )
    assert [r.status for r in result.results] == ["published"]


def test_an_injected_upload_still_overrides_the_default(wired):
    """The 02-01 seam survives the default: injection wins, no upload_asset call."""
    conn, _asset_id, channels = wired
    channel_id = channels["instagram"]
    fake = FakeZernioPublisher(platform="instagram")
    upload = RecordingUpload()

    result = _submit(
        conn, handles=("@wired_ig",), adapters={channel_id: fake}, upload=upload
    )

    assert upload.calls == [(result.content_uuid, r"C:\clips\tracer.jpg")]
    assert [r.status for r in result.results] == ["published"]


# ===========================================================================
# Deviation (Rule 1) -- an adapter with no recovery probe must still publish
# ===========================================================================


def test_first_publish_succeeds_without_a_published_post_id_probe(wired):
    """
    The bug the real adapter would have hit on its first ever post.

    `approve_and_begin` commits an intent marker for every channel inside the
    approval transaction (D-39/REQ-001), so a marker exists before the first
    attempt. The orchestrator's recovery branch keys off "a marker exists" and
    asks the adapter `published_post_id()` -- and the live `ZernioPublisher`
    deliberately has no such probe (plan 02-04: Zernio documents no lookup by a
    caller-supplied reference), so it answered `NeedsOperator`. Nothing could
    ever publish through the production adapter, and every existing test missed
    it because every fake DOES implement the probe.

    Fixed by passing the freshly-committed attempt ids into `publish_item`: this
    run's own marker is not crash residue. This test is the pin -- it drives an
    adapter with the probe REMOVED, which is what the live client is.
    """
    conn, _asset_id, channels = wired
    channel_id = channels["instagram"]

    class ProbelessPublisher(FakeZernioPublisher):
        """Exactly `ZernioPublisher`'s shape: three request surfaces, no probe."""

        published_post_id = None  # not callable -> `getattr` finds nothing usable

    fake = ProbelessPublisher(platform="instagram")
    result = _submit(
        conn, handles=("@wired_ig",), adapters={channel_id: fake}, upload=RecordingUpload()
    )

    assert [r.status for r in result.results] == ["published"], (
        "a first publish through an adapter with no recovery probe came back "
        f"{result.results[0].status!r} -- {result.results[0].error!r}"
    )
    assert fake.publish_call_count(result.content_item_id, channel_id) == 1
    assert pending_intents(conn, KIND) == []


# ===========================================================================
# TASK 3 -- the production adapter factory, per (account, platform)
# ===========================================================================


def test_production_path_constructs_zernio_per_account(wired, monkeypatch):
    """
    The second instance of the same gap class, pinned the same way.

    `production_adapters` was referenced by earlier plans as a key link and
    implemented by no task -- declared, invisible to tests, and depended on by
    02-07's live smoke. The spy patches `ZernioPublisher` AS RESOLVED BY
    `ops.submit` and drives `run_submit` with NO adapters injected, so the
    production default is the only thing that can produce a construction.

    Three assertions, and each rules out a different broken shape:
      * one construction per channel        -> not a shared singleton
      * (account_id, platform) per DB row   -> RESEARCH Pattern 2/3, each
                                               instance closes over ITS account
      * publishes flowed through those      -> the constructed instances are
        instances                              what the path actually used,
                                               not something built and dropped

    Delete the factory or its default wiring and `run_submit` has no adapters at
    all: zero constructions recorded, and this fails before it can assert
    anything else.
    """
    conn, _asset_id, channels = wired
    ig, tt = channels["instagram"], channels["tiktok"]

    constructed: list[dict] = []
    fakes: dict[str, FakeZernioPublisher] = {}

    def spy(*, account_id, platform, **kwargs):
        constructed.append({"account_id": account_id, "platform": platform})
        fake = FakeZernioPublisher(platform=platform, account_id=account_id)
        fakes[platform] = fake
        return fake

    monkeypatch.setattr(submit_module, "ZernioPublisher", spy)

    # `kind="video"` and the default SELF_ONLY visibility, so both channels are
    # buildable with no probe row at all -- this test is about which adapters get
    # constructed, and a payload refusal would silence it by never getting there.
    result = _submit(
        conn,
        handles=("@wired_ig", "@wired_tt"),
        upload=RecordingUpload(),
        kind="video",
    )

    assert constructed == [
        {"account_id": "zernio-ig", "platform": "instagram"},
        {"account_id": "zernio-tt", "platform": "tiktok"},
    ], "one ZernioPublisher per (account, platform), built from credential_ref"
    assert fakes["instagram"] is not fakes["tiktok"], "a shared adapter instance"

    assert [r.status for r in result.results] == ["published", "published"]
    assert fakes["instagram"].publish_call_count(result.content_item_id, ig) == 1
    assert fakes["tiktok"].publish_call_count(result.content_item_id, tt) == 1


def test_a_channel_with_no_credential_ref_fails_closed_without_its_siblings(
    wired, monkeypatch
):
    """
    D-40 isolation for a configuration gap, and no placeholder adapter anywhere.

    An account with an empty `credential_ref` has no Zernio accountId, so there
    is no honest adapter to build. Building one on a placeholder id would publish
    to nobody or to somebody else, and both are worse than a refusal that names
    the fix. The refusal lands BEFORE approval, so the channel leaves no intent
    marker for an operator to reconcile -- and its sibling publishes normally.
    """
    conn, asset_id, channels = wired
    ig = channels["instagram"]
    # A SECOND Instagram channel, so the only thing wrong with it is the missing
    # credential_ref. A Facebook channel would be refused one stage earlier for
    # lack of an ai_disclosure probe and this test would pass without ever
    # reaching the adapter factory.
    broken = _seed_channel(
        conn, asset_id, "@wired_ig_broken", platform="instagram", account=""
    )

    constructed: list[str] = []

    def spy(*, account_id, platform, **kwargs):
        constructed.append(account_id)
        return FakeZernioPublisher(platform=platform, account_id=account_id)

    monkeypatch.setattr(submit_module, "ZernioPublisher", spy)

    result = _submit(
        conn, handles=("@wired_ig", "@wired_ig_broken"), upload=RecordingUpload()
    )

    by_channel = {r.channel_id: r for r in result.results}
    assert by_channel[ig].status == "published"
    assert by_channel[broken].status == "refused"
    assert by_channel[broken].reason == "account_not_configured"
    assert "credential_ref" in by_channel[broken].error

    assert constructed == ["zernio-ig"], "a placeholder adapter was built anyway"
    assert pending_intents(conn, KIND) == []
    rows = _publications(conn, result.content_item_id)
    assert [r["channel_id"] for r in rows] == [ig]


def test_production_adapters_builds_real_instances_without_any_secret(wired):
    """
    The factory itself, unmocked. Constructing an adapter must not touch the store.

    RESEARCH Pattern 3: `credential_ref` holds the Zernio accountId, which is a
    REFERENCE and not a secret, and the one shared `zernio_api_key` is fetched by
    the client at CALL time (D-22). If that ever stopped being true this test
    would start needing a secret store to pass -- which is the signal, not a
    nuisance.
    """
    from connectors.zernio_client import ZernioPublisher

    conn, _asset_id, channels = wired
    adapters = production_adapters(conn, [channels["instagram"], channels["tiktok"]])

    assert set(adapters) == {channels["instagram"], channels["tiktok"]}
    ig_adapter = adapters[channels["instagram"]]
    assert isinstance(ig_adapter, ZernioPublisher)
    assert (ig_adapter.account_id, ig_adapter.platform) == ("zernio-ig", "instagram")
    assert adapters[channels["tiktok"]].account_id == "zernio-tt"


def test_an_unconfigured_account_refuses_every_port_method(wired):
    """
    The second line, for a caller that skipped `run_submit`'s check.

    `UnconfiguredAccount` is returned in the adapters dict rather than omitted,
    so one channel's configuration gap cannot take its siblings' posts down with
    it. That is only safe if the object itself cannot publish -- a placeholder
    that no-opped would be the "successful submit, no post" failure REQ-001 is
    about. Every method raises, and the message names the remediation.
    """
    conn, _asset_id, channels = wired
    channel_id = channels["facebook"]
    conn.execute(
        "UPDATE accounts SET credential_ref = %s WHERE channel_id = %s",
        ("   ", channel_id),
    )

    adapter = production_adapters(conn, [channel_id])[channel_id]
    assert isinstance(adapter, UnconfiguredAccount)

    for call in (
        adapter.creator_info,
        lambda: adapter.publish(
            content_item_id=1, channel_id=channel_id, asset_path="u", post_info={}
        ),
        lambda: adapter.get_analytics("p-1"),
    ):
        with pytest.raises(AccountNotConfigured) as exc:
            call()
        assert "credential_ref" in str(exc.value)
