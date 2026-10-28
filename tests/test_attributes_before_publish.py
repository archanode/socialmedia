"""
Criterion 4 / REQ-021: publishing is refused for an item with no
`content_attributes` row, before any platform call.

Why the refusal and not a repair
----------------------------------
REQ-021's substance is not "a row should exist". It is that the attributes were
chosen BEFORE the outcome was knowable, which is the only thing that makes
Brief §A5's attribute-level reads causal rather than retrofitted. So the guard
has exactly two outcomes -- a pre-existing row, or a refusal -- and no third
branch that writes, defaults or infers one. An inferred row is worse than a
missing one: in the table it is indistinguishable from an honest one, so it
poisons every later analysis silently instead of loudly.

`content_attributes`' primary key IS `content_item_id` (migration 002; §B5 gives
the table no `id`), so it holds zero or one row per item and there is no
`ON CONFLICT DO UPDATE` shape by which a late write masquerades as an on-time
one. "Before or never" is therefore a property of the schema, and this check is
a genuine test of the invariant rather than a proxy for it.

What this file pins, and in what order of strength
----------------------------------------------------
1. The unit behaviour of `enforce_attributes_present`, including that
   `AttributesNotSet` is caught by an `except PublishRefused` handler.
2. **The seam.** The refusal fires on the REAL `publish_item` path with a
   recording fake that fails the test if its `publish` method was reached. This
   is the assertion the unit tests cannot make: a module tested in isolation
   looks identical, in a green suite, to a module nobody wired in.
3. **The order at the seam**, recorded through a spy, mirroring
   `tests/test_provenance_before_upload.py`'s non-vacuity test.
4. Both `ops/submit.py` entry points -- `run_submit` (hand-written) and
   `submit_variant` (pipeline-made) -- inherit the check from that ONE call
   site, asserted through the real functions rather than by reading the source.

The mutation that justifies the shape of this file: removing the
`enforce_attributes_present` call from `publish/orchestrator.py` leaves every
test in section 1 green and turns sections 2-4 red. Recorded in the plan's
SUMMARY with the counts.
"""

from __future__ import annotations

import pathlib

import psycopg
import pytest
from PIL import Image

from connectors.fakes.fake_zernio import FakeZernioPublisher
from publish import guard, orchestrator
from publish.guard import (
    AttributesNotSet,
    AttributesPartial,
    PublishRefused,
    enforce_attributes_present,
    idempotency_key_for,
)
from publish.orchestrator import ChannelTarget, publish_item
from strategy.correlation import CATEGORICAL_COLUMNS

from ops.submit import (
    AttributesIncomplete,
    build_post_info,
    parse_attr_flags,
    run_submit,
)
from tests.test_publish_idempotency import ApprovalNotifier

pytestmark = pytest.mark.usefixtures("clean_b5_tables")

#: A complete, plausible operator attribute set. Six categorical columns, the
#: same six `strategy.correlation.CATEGORICAL_COLUMNS` names and the audit
#: reads. Constructed for these tests and labelled as constructed -- no calendar
#: produced it and no result may be read off it.
ATTRIBUTES = {
    "hook_type": "question",
    "format": "single_image",
    "topic_cluster": "card_strategy",
    "cta_type": "comment_prompt",
    "length_bucket": "short",
    "time_block": "evening",
    "story_type": "none",
}

_SLUG_SEQ = iter(range(1, 10_000))


def _next() -> int:
    return next(_SLUG_SEQ)


def _seed_channel(conn, asset_id: int, platform: str = "instagram") -> int:
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, 'active') RETURNING id",
        (asset_id, platform, f"@attr_{_next()}"),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO accounts (channel_id, credential_ref, status) "
        "VALUES (%s, 'zernio-acct', 'active')",
        (channel_id,),
    )
    return channel_id


def _seed_asset(conn) -> int:
    return conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES (%s, 'Gin Rummy Super', 'mobile gaming', 'active') RETURNING id",
        (f"attrs-{_next()}",),
    ).fetchone()[0]


def _seed_item(conn, asset_id: int, *, with_attributes: bool, asset_path: str) -> int:
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'generated') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO content_variants "
        "(content_item_id, label, asset_path, caption_text, is_selected) "
        "VALUES (%s, 'v1', %s, 'a caption. Made with AI.', true)",
        (item_id, asset_path),
    )
    if with_attributes:
        conn.execute(
            "INSERT INTO content_attributes "
            "(content_item_id, hook_type, format, topic_cluster, cta_type, "
            " length_bucket, time_block) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (item_id, *[ATTRIBUTES[c] for c in (
                "hook_type",
                "format",
                "topic_cluster",
                "cta_type",
                "length_bucket",
                "time_block",
            )]),
        )
    return item_id


@pytest.fixture()
def local_image(tmp_path) -> pathlib.Path:
    path = tmp_path / "hand-made.jpg"
    Image.new("RGB", (1080, 1350), (28, 64, 44)).save(path, quality=92)
    return path


class RecordingPublisher(FakeZernioPublisher):
    """
    The contract-grounded fake, with one addition: it FAILS the test if reached.

    A refusal that happens after the platform call is not a refusal, and the
    only way to observe that from outside is to make the platform call itself
    an assertion.
    """

    def publish(self, *args, **kwargs):  # type: ignore[override]
        raise AssertionError(
            "the connector was reached; the attributes refusal must land "
            "BEFORE any platform call"
        )


class RecordingUpload:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str | None]] = []

    def __call__(self, content_uuid: str, asset_path: str | None) -> str:
        self.calls.append((content_uuid, asset_path))
        return f"https://stub.invalid/{content_uuid}"


# ---------------------------------------------------------------------------
# 1. The unit behaviour
# ---------------------------------------------------------------------------


def test_an_item_with_no_attributes_row_is_refused(clean_b5_tables, local_image):
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=False, asset_path=str(local_image)
    )
    channel_id = _seed_channel(conn, asset_id)

    with pytest.raises(AttributesNotSet) as caught:
        enforce_attributes_present(
            conn,
            content_item_id=item_id,
            channel_id=channel_id,
            platform="instagram",
            idempotency_key=idempotency_key_for(item_id, channel_id),
        )
    assert caught.value.reason == "attributes_not_set"
    assert "REQ-021" in str(caught.value)


def test_the_refusal_is_caught_by_an_except_publish_refused_handler(
    clean_b5_tables, local_image
):
    """
    The subclass relationship, asserted through an actual `except` rather than
    `issubclass`.

    Every existing caller in this codebase writes `except PublishRefused`.
    `AttributesNotSet` being a member of that family is what makes all of them
    correct for the new rule without being touched -- which is the entire reason
    it is a sibling in the D-41 family and not a new exception type.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=False, asset_path=str(local_image)
    )
    channel_id = _seed_channel(conn, asset_id)

    caught: PublishRefused | None = None
    try:
        enforce_attributes_present(
            conn,
            content_item_id=item_id,
            channel_id=channel_id,
            platform="instagram",
            idempotency_key=idempotency_key_for(item_id, channel_id),
        )
    except PublishRefused as exc:
        caught = exc
    assert isinstance(caught, AttributesNotSet)
    assert issubclass(AttributesNotSet, PublishRefused)


def test_an_item_with_attributes_passes_and_the_check_writes_nothing(
    clean_b5_tables, local_image
):
    """
    Read-only, asserted as a row count rather than trusted.

    A gate that repaired the thing it checks would pass this test's first half
    and fail its second, which is the half that matters: see the module
    docstring on why an inferred attribute row is worse than a missing one.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=True, asset_path=str(local_image)
    )
    channel_id = _seed_channel(conn, asset_id)
    before = conn.execute("SELECT count(*) FROM content_attributes").fetchone()[0]

    enforce_attributes_present(
        conn,
        content_item_id=item_id,
        channel_id=channel_id,
        platform="instagram",
        idempotency_key=idempotency_key_for(item_id, channel_id),
    )

    assert conn.execute("SELECT count(*) FROM content_attributes").fetchone()[0] == before
    stored = conn.execute(
        "SELECT hook_type, time_block FROM content_attributes "
        "WHERE content_item_id = %s",
        (item_id,),
    ).fetchone()
    assert stored == (ATTRIBUTES["hook_type"], ATTRIBUTES["time_block"])


def test_an_unknown_content_item_is_refused_not_ignored(clean_b5_tables):
    """
    Fail-closed on the degenerate input. "No row because the item does not
    exist" and "no row because nobody tagged it" are the same answer to the
    question this guard asks, and the safe one.
    """
    conn = clean_b5_tables
    with pytest.raises(AttributesNotSet):
        enforce_attributes_present(
            conn,
            content_item_id=987_654_321,
            channel_id=1,
            platform="instagram",
            idempotency_key="987654321:1",
        )


def test_the_refusal_is_a_recorded_event(clean_b5_tables, local_image):
    """
    Routed through `_refuse`/`log_event` like every other member of the family:
    a breaker that trips without leaving a trace is indistinguishable from a
    system that has quietly stopped working.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=False, asset_path=str(local_image)
    )
    channel_id = _seed_channel(conn, asset_id)

    with pytest.raises(AttributesNotSet):
        enforce_attributes_present(
            conn,
            content_item_id=item_id,
            channel_id=channel_id,
            platform="instagram",
            idempotency_key=idempotency_key_for(item_id, channel_id),
        )

    row = conn.execute(
        "SELECT detail FROM events WHERE category = 'publish.refused' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert row is not None, "the refusal wrote no event"
    assert row[0]["reason"] == "attributes_not_set"
    assert row[0]["content_item_id"] == item_id
    assert row[0]["channel_id"] == channel_id


def test_the_guard_has_no_repair_parameter():
    """
    A bypass with a helpful name is still a bypass, and this is the one somebody
    will reach for -- "just default the attributes, the operator forgot".
    Asserted on the signature so adding it turns this red rather than being
    reviewed by nobody.
    """
    import inspect

    names = set(inspect.signature(enforce_attributes_present).parameters)
    assert not (
        names & {"create", "default", "infer", "attributes", "repair", "force"}
    ), sorted(names)


# ---------------------------------------------------------------------------
# 2. The seam: the REAL publish path, before any connector call
# ---------------------------------------------------------------------------


def _publish(conn, item_id: int, channel_id: int, upload, publisher=None):
    """
    Drive the real `publish_item`. Nothing between it and the guard is faked
    except the transport and the upload seam, both of which are the injection
    points the publish suite already uses.
    """
    fake = publisher if publisher is not None else FakeZernioPublisher(
        platform="instagram"
    )
    target = ChannelTarget(
        channel_id=channel_id,
        platform="instagram",
        post_info=build_post_info("instagram", "a caption. Made with AI."),
    )
    results = publish_item(conn, item_id, [target], {channel_id: fake}, upload)
    return results, fake


def test_the_publish_path_refuses_before_the_connector_is_reached(
    clean_b5_tables, local_image
):
    """
    THE test of this plan. Everything in section 1 would pass with the guard
    left unwired.

    `RecordingPublisher.publish` raises an AssertionError if it is ever called,
    so "the refusal happened first" is enforced by the fake rather than inferred
    from a status string. The upload is checked too: bytes in a world-readable
    bucket cannot be recalled.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=False, asset_path=str(local_image)
    )
    channel_id = _seed_channel(conn, asset_id)
    upload = RecordingUpload()

    results, _fake = _publish(
        conn,
        item_id,
        channel_id,
        upload,
        publisher=RecordingPublisher(platform="instagram"),
    )

    assert [r.status for r in results] == ["refused"]
    assert results[0].reason == "attributes_not_set"
    assert upload.calls == []
    assert conn.execute("SELECT count(*) FROM publications").fetchone()[0] == 0


def test_a_tagged_item_publishes_through_the_same_path(clean_b5_tables, local_image):
    """
    The other direction, and it matters as much: a control that refuses the
    legitimate case gets switched off, and a switched-off control reads as
    covered.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=True, asset_path=str(local_image)
    )
    channel_id = _seed_channel(conn, asset_id)
    upload = RecordingUpload()

    results, fake = _publish(conn, item_id, channel_id, upload)

    assert [r.status for r in results] == ["published"]
    assert fake.publish_call_count(item_id, channel_id) == 1
    assert len(upload.calls) == 1


def test_the_attributes_check_is_actually_reached_on_the_publish_path(
    clean_b5_tables, local_image, monkeypatch
):
    """
    Non-vacuity plus ORDER, the `test_provenance_before_upload.py` shape.

    Driven on the LEGITIMATE path, where nothing else has any reason to refuse,
    so "it was called" cannot be satisfied by some other failure. The order is
    asserted as well as the call: a check that ran after the platform call would
    satisfy "it was called" and protect nothing.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=True, asset_path=str(local_image)
    )
    channel_id = _seed_channel(conn, asset_id)

    order: list[str] = []
    real_guard = orchestrator.enforce_publish_invariants
    real_attrs = orchestrator.enforce_attributes_present

    def guard_spy(*args, **kwargs):
        order.append("invariants")
        return real_guard(*args, **kwargs)

    def attrs_spy(*args, **kwargs):
        order.append("attributes")
        return real_attrs(*args, **kwargs)

    monkeypatch.setattr(orchestrator, "enforce_publish_invariants", guard_spy)
    monkeypatch.setattr(orchestrator, "enforce_attributes_present", attrs_spy)

    class OrderingUpload(RecordingUpload):
        def __call__(self, content_uuid, asset_path):
            order.append("upload")
            return super().__call__(content_uuid, asset_path)

    class OrderingPublisher(FakeZernioPublisher):
        def publish(self, *args, **kwargs):  # type: ignore[override]
            order.append("platform")
            return super().publish(*args, **kwargs)

    results, _fake = _publish(
        conn,
        item_id,
        channel_id,
        OrderingUpload(),
        publisher=OrderingPublisher(platform="instagram"),
    )

    assert [r.status for r in results] == ["published"]
    assert order == ["invariants", "attributes", "upload", "platform"], order


def test_an_already_published_item_still_reports_already_published(
    clean_b5_tables, local_image
):
    """
    The ordering of the two guards, asserted where it is observable.

    An item that already published AND lacks attributes must come back as
    `already_published`. That is the fact the caller has to act on -- "do not
    post again" outranks "this was never tagged", and the second is not fixable
    by retrying anyway. If the attributes check ran first, REQ-001's refusal
    would be masked by REQ-021's on exactly the rows where a double-post is
    possible.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=False, asset_path=str(local_image)
    )
    channel_id = _seed_channel(conn, asset_id)
    conn.execute(
        "INSERT INTO publications "
        "(content_item_id, channel_id, idempotency_key, status, ai_disclosed, "
        " platform_post_id) VALUES (%s, %s, %s, 'published', true, 'p-1')",
        (item_id, channel_id, idempotency_key_for(item_id, channel_id)),
    )

    results, _fake = _publish(
        conn,
        item_id,
        channel_id,
        RecordingUpload(),
        publisher=RecordingPublisher(platform="instagram"),
    )
    assert [r.reason for r in results] == ["already_published"]


def test_a_sibling_channel_is_refused_independently(clean_b5_tables, local_image):
    """
    D-40: channels are independent acts. An untagged item is untagged for all of
    them, so all of them refuse -- but each gets its own result and its own
    event, rather than the fan-out aborting on the first.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=False, asset_path=str(local_image)
    )
    first = _seed_channel(conn, asset_id)
    second = _seed_channel(conn, asset_id)

    targets = [
        ChannelTarget(
            channel_id=cid,
            platform="instagram",
            post_info=build_post_info("instagram", "a caption. Made with AI."),
        )
        for cid in (first, second)
    ]
    adapters = {cid: RecordingPublisher(platform="instagram") for cid in (first, second)}
    results = publish_item(conn, item_id, targets, adapters, RecordingUpload())

    assert [r.status for r in results] == ["refused", "refused"]
    assert {r.channel_id for r in results} == {first, second}
    refusals = conn.execute(
        "SELECT count(*) FROM events WHERE category = 'publish.refused' "
        "AND detail->>'reason' = 'attributes_not_set'"
    ).fetchone()[0]
    assert refusals == 2


# ---------------------------------------------------------------------------
# 3. Both ops/submit.py entry points inherit it from the one call site
# ---------------------------------------------------------------------------


def test_run_submit_writes_the_attributes_row_in_the_items_transaction(
    clean_b5_tables, local_image
):
    """
    The hand-written path. REQ-021 says EVERY post, and an operator's own JPEG
    is a post -- so `run_submit` now demands the six categorical values and
    writes them in the same transaction as the `content_items` row.

    Asserted as a joined read, so an item written without its attributes fails
    here rather than three steps later at the guard.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    channel_id = _seed_channel(conn, asset_id)
    handle = conn.execute(
        "SELECT handle FROM channels WHERE id = %s", (channel_id,)
    ).fetchone()[0]
    slug = conn.execute(
        "SELECT slug FROM assets WHERE id = %s", (asset_id,)
    ).fetchone()[0]

    notifier = ApprovalNotifier()
    result = run_submit(
        conn,
        asset_slug=slug,
        file_path=str(local_image),
        kind="image",
        caption="a hand-written post. Made with AI.",
        channel_handles=[handle],
        attributes=ATTRIBUTES,
        notifier=notifier,
        adapter_for=lambda target, cred: FakeZernioPublisher(platform="instagram"),
        upload=RecordingUpload(),
    )

    stored = conn.execute(
        "SELECT ca.hook_type, ca.time_block, ca.uses_trend_audio "
        "FROM content_items ci JOIN content_attributes ca "
        "ON ca.content_item_id = ci.id WHERE ci.id = %s",
        (result.content_item_id,),
    ).fetchone()
    assert stored == (ATTRIBUTES["hook_type"], ATTRIBUTES["time_block"], False)
    assert [r.status for r in result.results] == ["published"]


@pytest.mark.parametrize(
    "attributes",
    [
        {},
        {k: v for k, v in ATTRIBUTES.items() if k != "time_block"},
        ATTRIBUTES | {"hook_type": "   "},
        ATTRIBUTES | {"hook_type": None},
        ATTRIBUTES | {"hok_type": "question"},
        "hook_type=question",
    ],
)
def test_run_submit_refuses_an_incomplete_attribute_set_before_writing_anything(
    clean_b5_tables, local_image, attributes
):
    """
    Refused BEFORE the `content_items` INSERT, asserted by the row count.

    Refusing after the insert would leave an item in the table that the publish
    guard will refuse forever -- present, draft, looking publishable, and
    unfixable without a manual attributes write nobody would know to make.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    channel_id = _seed_channel(conn, asset_id)
    handle = conn.execute(
        "SELECT handle FROM channels WHERE id = %s", (channel_id,)
    ).fetchone()[0]
    slug = conn.execute(
        "SELECT slug FROM assets WHERE id = %s", (asset_id,)
    ).fetchone()[0]

    with pytest.raises(AttributesIncomplete):
        run_submit(
            conn,
            asset_slug=slug,
            file_path=str(local_image),
            kind="image",
            caption="a hand-written post. Made with AI.",
            channel_handles=[handle],
            attributes=attributes,
            notifier=ApprovalNotifier(),
        )

    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 0
    assert conn.execute("SELECT count(*) FROM content_attributes").fetchone()[0] == 0


def test_submit_variant_inherits_the_check_from_the_same_call_site(
    clean_b5_tables, local_image, monkeypatch
):
    """
    The pipeline-made path, through the REAL `submit_variant`.

    `submit_variant` writes no rows by design -- the item already exists, made
    by the calendar, which writes its attributes atomically. So there is nothing
    to change here, and this test's job is to prove that: the untagged case is
    refused, and it is refused by the guard at `publish_item`'s seam rather than
    by a second copy of the check somebody added to `ops/submit.py`.
    """
    from ops import submit as submit_module

    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    channel_id = _seed_channel(conn, asset_id)
    handle = conn.execute(
        "SELECT handle FROM channels WHERE id = %s", (channel_id,)
    ).fetchone()[0]
    item_id = _seed_item(
        conn, asset_id, with_attributes=False, asset_path=str(local_image)
    )
    # `submit_variant`'s four structural refusals are about the VARIANT, not
    # about attributes; stubbing the lookup keeps this test on the one question
    # it asks. The real function is exercised from `_publishable_variant`
    # onward by tests/test_submit_variant.py.
    monkeypatch.setattr(
        submit_module,
        "_publishable_variant",
        lambda conn_, cid: {
            "asset_id": asset_id,
            "kind": "image",
            "caption": "a caption. Made with AI.",
            "asset_path": str(local_image),
            # None is the RIGHT value, not a filler: this is a hand-written
            # item with no calendar row, and `post_info_for` reads None as
            # "no placement", which is what the payload looked like before
            # placements existed. The key was missing entirely until
            # 2026-09-11, and the stub drifting from the real return shape is
            # what `test_the_stub_shape_matches_the_real_one` now guards.
            "format": None,
            "content_uuid": conn.execute(
                "SELECT uuid::text FROM content_items WHERE id = %s", (cid,)
            ).fetchone()[0],
        },
    )

    notifier = ApprovalNotifier()
    result = submit_module.submit_variant(
        conn,
        content_item_id=item_id,
        channel_handles=[handle],
        notifier=notifier,
        adapter_for=lambda target, cred: RecordingPublisher(platform="instagram"),
        upload=RecordingUpload(),
    )
    assert [r.reason for r in result.results] == ["attributes_not_set"]


def test_the_orchestrator_calls_the_check_from_exactly_one_place():
    """
    The structural half of "one call site".

    A second call would not be caught by any behavioural test -- both would
    pass, both would refuse the same items -- and it is exactly the shape D-41
    exists to prevent: two readings of one rule that agree today and drift on
    the day somebody edits one.
    """
    import ast

    from config import settings

    source = (settings.REPO_ROOT / "publish" / "orchestrator.py").read_text(
        encoding="utf-8"
    )
    tree = ast.parse(source)
    call_lines = [
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", getattr(node.func, "attr", ""))
        == "enforce_attributes_present"
    ]
    assert len(call_lines) == 1, (
        f"enforce_attributes_present is called from {len(call_lines)} places "
        f"in publish/orchestrator.py (lines {call_lines}); D-41 wants one"
    )


# ---------------------------------------------------------------------------
# 4. The CLI's --attr parsing
# ---------------------------------------------------------------------------


def test_attr_flags_parse_into_the_mapping_run_submit_wants():
    parsed = parse_attr_flags(
        [f"{name}={value}" for name, value in ATTRIBUTES.items()]
    )
    assert parsed == ATTRIBUTES


def test_an_attr_value_may_contain_an_equals_sign():
    assert parse_attr_flags(["template_id=a=b"]) == {"template_id": "a=b"}


@pytest.mark.parametrize("raw", [["hook_type"], ["=question"], [""]])
def test_a_malformed_attr_flag_is_refused(raw):
    with pytest.raises(AttributesIncomplete):
        parse_attr_flags(raw)


def test_a_repeated_attr_name_is_refused_rather_than_overwritten():
    """
    Last-one-wins is how the wrong attribute gets recorded from an edited shell
    history, and it is the version of that bug nobody sees.
    """
    with pytest.raises(AttributesIncomplete) as caught:
        parse_attr_flags(["hook_type=question", "hook_type=statement"])
    assert "twice" in str(caught.value)


# ---------------------------------------------------------------------------
# 5. Existence is not completeness (WR-05), at BOTH tiers
#
# 05-VERIFICATION: `enforce_attributes_present` was `SELECT 1`, and all six
# categorical columns were NULLABLE in production, so an all-NULL row satisfied
# REQ-021 completely -- and the schema check showed there was no second line of
# defence behind the guard either. Migration 011 closes the schema tier; the
# guard's own completeness check closes the enforcement tier. They are proven
# separately and deliberately: either alone leaves the requirement resting on
# something one diff can relax without anybody noticing, which is exactly the
# state WR-05 described.
# ---------------------------------------------------------------------------

MIGRATION_011 = (
    pathlib.Path(__file__).resolve().parents[1]
    / "db"
    / "migrations"
    / "011_content_attributes_complete.sql"
)


class _RolledBack(Exception):
    """Sentinel: unwind the transaction that relaxed the schema."""


def _relax_and_probe(conn, *, column, value, channel_id, item_id):
    """
    Drop the schema tier for ONE column inside a transaction, then ask the guard.

    The relaxation is real DDL against the real table, undone by letting this
    sentinel unwind the transaction -- Postgres DDL is transactional, so the
    table is back to its migrated shape by the time this returns. That is the
    whole point of doing it this way: the guard is asked its question in exactly
    the world a later migration would leave behind if it relaxed a column, which
    is the scenario WR-05's history says to expect. A stub connection could not
    make that claim, because a stub is not the schema.
    """
    captured: list[PublishRefused] = []
    try:
        with conn.transaction():
            conn.execute(
                f"ALTER TABLE content_attributes "
                f"ALTER COLUMN {column} DROP NOT NULL"
            )
            conn.execute(
                "ALTER TABLE content_attributes "
                "DROP CONSTRAINT content_attributes_categoricals_not_blank"
            )
            columns = ", ".join(ATTRIBUTES)
            placeholders = ", ".join(["%s"] * len(ATTRIBUTES))
            row = dict(ATTRIBUTES) | {column: value}
            conn.execute(
                f"INSERT INTO content_attributes (content_item_id, {columns}) "
                f"VALUES (%s, {placeholders})",
                (item_id, *[row[name] for name in ATTRIBUTES]),
            )
            try:
                enforce_attributes_present(
                    conn,
                    content_item_id=item_id,
                    channel_id=channel_id,
                    platform="instagram",
                    idempotency_key=idempotency_key_for(item_id, channel_id),
                )
            except PublishRefused as exc:
                captured.append(exc)
            raise _RolledBack
    except _RolledBack:
        pass
    return captured


@pytest.mark.parametrize("value", [None, "", "   "])
@pytest.mark.parametrize("column", sorted(ATTRIBUTES))
def test_a_row_that_exists_but_says_nothing_is_refused_by_the_guard(
    clean_b5_tables, local_image, column, value
):
    """
    The all-NULL row 05-VERIFICATION found, one column at a time and blank too.

    Eighteen combinations rather than one, because "the guard checks
    completeness" is a claim about every column: a check that read five of six
    would pass this file if the sixth were the one nobody parametrised. Blanks
    are in because `''` is not NULL -- it survives a NOT NULL, and in the
    correlation audit it tallies as a real level instead of raising, so it is
    the quieter of the two holes.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=False, asset_path=str(local_image)
    )
    channel_id = _seed_channel(conn, asset_id)

    captured = _relax_and_probe(
        conn, column=column, value=value, channel_id=channel_id, item_id=item_id
    )

    assert captured, (
        f"a content_attributes row with {column}={value!r} was accepted; the "
        f"guard proved the row EXISTS, not that it says anything"
    )
    exc = captured[0]
    assert isinstance(exc, AttributesPartial)
    assert exc.reason == "attributes_partial"
    assert exc.reason != AttributesNotSet.reason, (
        "the two facts must stay countable apart in the events table"
    )
    assert column in str(exc)
    assert "REQ-021" in str(exc)
    # Every existing `except AttributesNotSet` / `except PublishRefused` in the
    # tree is already correct for it, which is why this is a subclass.
    assert isinstance(exc, AttributesNotSet)
    assert isinstance(exc, PublishRefused)


def test_a_complete_row_still_passes_when_the_schema_is_relaxed(
    clean_b5_tables, local_image
):
    """
    Non-vacuity for the probe above: it is the HOLE that is refused, not the DDL.

    Without this, a `_relax_and_probe` that refused everything -- or a guard
    that refused every row -- would look identical in the eighteen cases above.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=False, asset_path=str(local_image)
    )
    channel_id = _seed_channel(conn, asset_id)

    captured = _relax_and_probe(
        conn,
        column="hook_type",
        value=ATTRIBUTES["hook_type"],
        channel_id=channel_id,
        item_id=item_id,
    )
    assert captured == []


def test_the_partial_refusal_names_the_columns_in_its_forensic_event(
    clean_b5_tables, local_image, monkeypatch
):
    """
    The event says WHICH columns, not merely that something was wrong.

    `_refuse` writes before the exception unwinds so a refusal leaves a trail;
    a trail reading "attributes_partial" and nothing else sends whoever finds it
    back to the row to work out what this code already knew.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=False, asset_path=str(local_image)
    )
    channel_id = _seed_channel(conn, asset_id)

    seen: list[dict] = []
    real_log_event = guard.log_event

    def capture(target, category, **detail):
        seen.append({"category": category, **detail})
        return real_log_event(target, category, **detail)

    monkeypatch.setattr(guard, "log_event", capture)
    captured = _relax_and_probe(
        conn, column="cta_type", value=None, channel_id=channel_id, item_id=item_id
    )

    assert captured and isinstance(captured[0], AttributesPartial)
    refusals = [e for e in seen if e["category"] == "publish.refused"]
    assert len(refusals) == 1, seen
    assert refusals[0]["reason"] == "attributes_partial"
    assert refusals[0]["unset_columns"] == ["cta_type"]
    assert refusals[0]["content_item_id"] == item_id


@pytest.mark.parametrize("column", sorted(ATTRIBUTES))
def test_the_schema_refuses_the_same_shape_the_guard_refuses(
    clean_b5_tables, local_image, column
):
    """
    Migration 011's tier, proven as behaviour rather than as a file on disk.

    A NULL is a NotNullViolation and a blank is a CheckViolation -- two
    constraints because they are two different holes, and the second is the one
    NOT NULL on its own would have let straight through.
    """
    conn = clean_b5_tables
    asset_id = _seed_asset(conn)
    item_id = _seed_item(
        conn, asset_id, with_attributes=False, asset_path=str(local_image)
    )
    columns = ", ".join(ATTRIBUTES)
    placeholders = ", ".join(["%s"] * len(ATTRIBUTES))

    for bad, expected in (
        (None, psycopg.errors.NotNullViolation),
        ("", psycopg.errors.CheckViolation),
        ("  ", psycopg.errors.CheckViolation),
    ):
        row = dict(ATTRIBUTES) | {column: bad}
        with pytest.raises(expected):
            with conn.transaction():
                conn.execute(
                    f"INSERT INTO content_attributes "
                    f"(content_item_id, {columns}) "
                    f"VALUES (%s, {placeholders})",
                    (item_id, *[row[name] for name in ATTRIBUTES]),
                )


def test_the_schema_tier_covers_exactly_the_columns_the_audit_reads():
    """
    The six are `strategy.correlation.CATEGORICAL_COLUMNS`, at every tier.

    Derived from that constant rather than transcribed, so a seventh categorical
    column added to the audit without a migration turns this red instead of
    being quietly exempt from the requirement the audit exists to check.
    """
    assert set(ATTRIBUTES) == set(CATEGORICAL_COLUMNS)
    migration = MIGRATION_011.read_text(encoding="utf-8")
    # 038 added the seventh: NOT NULL with a default (production had rows),
    # and the not-blank check re-created over all seven.
    story = (MIGRATION_011.parent / "038_content_attributes_story_type.sql").read_text(
        encoding="utf-8"
    )
    assert "story_type TEXT NOT NULL DEFAULT 'unspecified'" in story
    for column in CATEGORICAL_COLUMNS:
        if column == "story_type":
            assert f"btrim({column})" in story, column
            continue
        assert f"ALTER COLUMN {column}" in migration, column
        assert f"btrim({column})" in migration, column
        assert f"btrim({column})" in story, column
    # `uses_trend_audio` is already NOT NULL and `template_id` is an identifier,
    # not a category -- neither belongs to the six, and neither is touched.
    assert "template_id" not in migration.split("ALTER TABLE content_attributes", 1)[1]


def test_the_guard_and_the_schema_are_independent_tiers_not_one_tier_twice():
    """
    The guard must not have been implemented by trusting the schema.

    A completeness check written as "the schema guarantees it" is not a second
    tier -- it is the first tier with a comment. So the guard's source is
    checked for the two things that make it independent: it selects the six
    columns by name, and it tests each returned value itself.
    """
    source = pathlib.Path(guard.__file__).read_text(encoding="utf-8")
    body = source.split("def enforce_attributes_present", 1)[1].split("\ndef ", 1)[0]
    assert "SELECT 1 FROM content_attributes" not in source, (
        "the existence-only query is back; WR-05 is reopened"
    )
    assert "CATEGORICAL_COLUMNS" in body
    assert "is None or not str(value).strip()" in body, (
        "the guard no longer tests the values it read, so it is trusting "
        "migration 011 rather than standing beside it"
    )
