r"""
A test-campaign post is never published, and promoting one displaces nobody.

Operator, 2026-09-24: "a test enviorment where i can push with you new post
strategy/tactics to any of the channels, without scheduling it, just in order
to see the result, and if succesful to be able to replace existing scheduled
posts"; the displaced post "is not declined it is just pushed after the new
one".

THE FIRST TEST HERE IS THE ONE THAT MATTERS. "Unscheduled" is the obvious way
to encode a test post and it is the one shape that publishes IMMEDIATELY:
`ops/publish_tick.py` offers anything matching

    planned_for IS NULL OR planned_for <= now()

so a slotless item is not "not due", it is "due now". A test post reaching a
live brand account is the entire failure mode of this feature, and the flag is
excluded by name in all three of that module's selection queries rather than
relying on a property that reads as its own opposite.
"""

from __future__ import annotations

import pytest

from ops import publish_tick
from ops.test_campaign import (
    NoSlotToTake,
    NotATestItem,
    NotPromotable,
    create_test_item,
    list_test_items,
    promote,
)


def _asset(conn, slug: str = "tc-asset") -> int:
    return int(
        conn.execute(
            "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') "
            "RETURNING id",
            (slug, slug),
        ).fetchone()[0]
    )


def _channel(conn, asset_id: int) -> int:
    return int(
        conn.execute(
            "INSERT INTO channels (asset_id, platform, handle, autonomy_level, "
            "status) VALUES (%s, 'facebook', 'tc', 'gated', 'active') RETURNING id",
            (asset_id,),
        ).fetchone()[0]
    )


def _tactic_on(conn, asset_id: int, channel_id: int | None) -> int:
    """
    A tactic reachable from a channel, because that is the only link there is.

    `content_items` has no channel column: an item belongs to a channel via
    `tactic_id -> tactics.strategy_id -> strategies.channel_id`. Seeding items
    without this chain is what let the first version of `promote` scope by
    ASSET and still pass every test.
    """
    strategy_id = int(
        conn.execute(
            "INSERT INTO strategies (asset_id, channel_id, level, version, "
            "status, created_by_agent) VALUES (%s, %s, 'channel', 1, 'draft', "
            "'smm') RETURNING id",
            (asset_id, channel_id),
        ).fetchone()[0]
    )
    return int(
        conn.execute(
            "INSERT INTO tactics (strategy_id, owner_agent, description, "
            "target_kpi, mechanism, eval_window_days, status) "
            "VALUES (%s, 'smm', 'd', 'k', 'm', 7, 'active') RETURNING id",
            (strategy_id,),
        ).fetchone()[0]
    )


def _scheduled(
    conn, asset_id: int, *, days: int, status: str = "generated",
    channel_id: int | None = None,
) -> int:
    tactic_id = _tactic_on(conn, asset_id, channel_id) if channel_id else None
    return int(
        conn.execute(
            "INSERT INTO content_items (asset_id, tactic_id, kind, status, "
            "planned_for) VALUES (%s, %s, 'image', %s, "
            "now() + make_interval(days => %s)) RETURNING id",
            (asset_id, tactic_id, status, days),
        ).fetchone()[0]
    )


def _generated_test_item(
    conn, asset_id: int, *, channel_id: int | None = None, promotable: bool = True
) -> int:
    """
    A test post, by default in the state `promote` requires.

    PROMOTABLE BY DEFAULT, because that is what the tests below are about, and
    because the alternative shipped an incident: on 2026-09-24 twenty-four test
    posts were promoted into the live schedule with no `generation_jobs`
    lineage, no `content_attributes` and no tactic. Every one would have been
    refused -- by D-50 at the publish tick and by `load_direction` at
    generation -- and the schedule looked full for four weeks. `promote` now
    refuses that shape, so a fixture that builds it is testing the refusal
    rather than the rotation.

    `promotable=False` builds the OLD shape deliberately, for the test that
    pins the refusal.
    """
    tactic_id = _tactic_on(conn, asset_id, channel_id) if channel_id else None
    item_id = create_test_item(
        conn,
        asset_id=asset_id,
        tactic_id=tactic_id,
        kind="image",
        attributes=(
            {
                "format": "single_image",
                "topic_cluster": "the_mechanic",
                "hook_type": "plain_statement",
                "cta_type": "none",
                "length_bucket": "short",
            }
            if promotable
            else None
        ),
    )
    conn.execute(
        "UPDATE content_items SET status = 'generated' WHERE id = %s", (item_id,)
    )
    if promotable:
        # A variant WITH LINEAGE. The `generation_jobs` row is the whole point
        # of D-50: it is the only evidence the bytes came out of this pipeline
        # rather than out of a bucket somebody dropped a file into.
        variant_id = conn.execute(
            "INSERT INTO content_variants (content_item_id, label, is_selected) "
            "VALUES (%s, 'v1', TRUE) RETURNING id",
            (item_id,),
        ).fetchone()[0]
        job_id = conn.execute(
            "INSERT INTO generation_jobs (variant_id, provider, model, "
            " request_json, status) VALUES (%s, 'local', 'test', '{}', "
            " 'completed') RETURNING id",
            (variant_id,),
        ).fetchone()[0]
        conn.execute(
            "UPDATE content_variants SET generation_job_id = %s WHERE id = %s",
            (job_id, variant_id),
        )
        if tactic_id is None:
            conn.execute(
                "UPDATE content_items SET tactic_id = %s WHERE id = %s",
                (_tactic_on(conn, asset_id, None), item_id),
            )
    return item_id


# --------------------------------------------------------------- safety ---


def test_a_test_post_is_never_offered_for_publishing(clean_b5_tables):
    """
    THE WHOLE POINT. It has no `planned_for`, which the publish tick reads as
    DUE NOW -- so without the flag this item would be offered on the next tick
    and could reach a live channel.
    """
    conn = clean_b5_tables
    asset_id = _asset(conn)
    item_id = _generated_test_item(conn, asset_id)

    offerable = publish_tick.due_for_publication(conn, asset_id, limit=50)

    assert item_id not in [int(i) for i in offerable]


def test_an_identical_NON_test_post_IS_offered(clean_b5_tables):
    """
    NON-VACUITY, and this is what makes the test above mean something. The only
    difference between these two rows is the flag; if the query stopped
    selecting on anything, the first test would pass for the wrong reason.
    """
    conn = clean_b5_tables
    asset_id = _asset(conn)
    real_id = int(
        conn.execute(
            "INSERT INTO content_items (asset_id, kind, status) "
            "VALUES (%s, 'image', 'generated') RETURNING id",
            (asset_id,),
        ).fetchone()[0]
    )

    offerable = [int(i) for i in publish_tick.due_for_publication(conn, asset_id, limit=50)]

    assert real_id in offerable


def test_the_flag_and_the_row_are_written_together(clean_b5_tables):
    """
    A test item that existed for one tick without its flag would be a live post
    waiting for the publish cadence, so the INSERT sets both.
    """
    conn = clean_b5_tables
    item_id = create_test_item(
        conn, asset_id=_asset(conn), tactic_id=None, kind="image"
    )

    is_test, slot = conn.execute(
        "SELECT is_test, planned_for FROM content_items WHERE id = %s", (item_id,)
    ).fetchone()
    assert is_test is True
    assert slot is None


# ------------------------------------------------------------ promotion ---


def test_promoting_takes_the_first_slot_and_pushes_the_rest_back(clean_b5_tables):
    """
    The operator's rule: "the old one is not declined it is just pushed after
    the new one". Each scheduled item moves to the slot of the one behind it.
    """
    conn = clean_b5_tables
    asset_id = _asset(conn)
    channel_id = _channel(conn, asset_id)
    first = _scheduled(conn, asset_id, days=1, channel_id=channel_id)
    second = _scheduled(conn, asset_id, days=3, channel_id=channel_id)
    third = _scheduled(conn, asset_id, days=5, channel_id=channel_id)
    slots = {
        i: conn.execute(
            "SELECT planned_for FROM content_items WHERE id = %s", (i,)
        ).fetchone()[0]
        for i in (first, second, third)
    }
    test_id = _generated_test_item(conn, asset_id)

    result = promote(conn, test_id, channel_id=channel_id, author="operator")

    after = {
        i: conn.execute(
            "SELECT planned_for FROM content_items WHERE id = %s", (i,)
        ).fetchone()[0]
        for i in (test_id, first, second, third)
    }
    assert result.took_slot_from == first
    assert after[test_id] == slots[first], "the test post takes the first slot"
    assert after[first] == slots[second], "the displaced post moves one slot back"
    assert after[second] == slots[third]
    assert after[third] > slots[third], "the last keeps its own spacing"


def test_nothing_is_declined_by_a_promotion(clean_b5_tables):
    """
    The economic argument, asserted: a bumped post has already cost a brief, a
    render and its gates. The slot is the scarce thing, not the content.
    """
    conn = clean_b5_tables
    asset_id = _asset(conn)
    channel_id = _channel(conn, asset_id)
    first = _scheduled(conn, asset_id, days=1, channel_id=channel_id)
    second = _scheduled(conn, asset_id, days=3, channel_id=channel_id)
    test_id = _generated_test_item(conn, asset_id)

    promote(conn, test_id, channel_id=channel_id, author="operator")

    statuses = dict(
        conn.execute(
            "SELECT id, status FROM content_items WHERE id = ANY(%s)",
            ([first, second],),
        ).fetchall()
    )
    assert set(statuses.values()) == {"generated"}


def test_a_promoted_item_stops_being_a_test_and_becomes_publishable(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = _asset(conn)
    channel_id = _channel(conn, asset_id)
    _scheduled(conn, asset_id, days=1, channel_id=channel_id)
    test_id = _generated_test_item(conn, asset_id)

    promote(conn, test_id, channel_id=channel_id, author="operator")

    is_test, slot = conn.execute(
        "SELECT is_test, planned_for FROM content_items WHERE id = %s", (test_id,)
    ).fetchone()
    assert is_test is False
    assert slot is not None


def test_promoting_a_normal_post_is_refused(clean_b5_tables):
    """An item with a slot would end up holding two."""
    conn = clean_b5_tables
    asset_id = _asset(conn)
    channel_id = _channel(conn, asset_id)
    scheduled = _scheduled(conn, asset_id, days=1, channel_id=channel_id)

    with pytest.raises(NotATestItem):
        promote(conn, scheduled, channel_id=channel_id, author="operator")


def test_promoting_with_no_schedule_to_displace_is_refused(clean_b5_tables):
    """There is no slot to take, and inventing one is the calendar's job."""
    conn = clean_b5_tables
    asset_id = _asset(conn)
    channel_id = _channel(conn, asset_id)
    test_id = _generated_test_item(conn, asset_id)

    with pytest.raises(NoSlotToTake):
        promote(conn, test_id, channel_id=channel_id, author="operator")


def test_an_item_that_actually_PUBLISHED_is_not_shifted(clean_b5_tables):
    """
    Its slot is history, not a reservation.

    SEEDED WITH A `publications` ROW, not with `status='published'`. The first
    version of this test used the status and passed against a value production
    does not write: this system leaves a posted item at `approved` and records
    the fact in `publications`. Running the push button on real data offered
    clickbid item 69's slot -- live on two channels since 09-18 -- because the
    status list excluded almost nothing that had actually gone out.
    """
    conn = clean_b5_tables
    asset_id = _asset(conn)
    channel_id = _channel(conn, asset_id)
    gone = _scheduled(conn, asset_id, days=1, status="approved", channel_id=channel_id)
    conn.execute(
        "INSERT INTO publications (content_item_id, channel_id, idempotency_key, "
        "ai_disclosed, status, published_at) "
        "VALUES (%s, %s, %s, TRUE, 'published', now())",
        (gone, channel_id, f"test-key-{gone}"),
    )
    live = _scheduled(conn, asset_id, days=3, channel_id=channel_id)
    was = conn.execute(
        "SELECT planned_for FROM content_items WHERE id = %s", (gone,)
    ).fetchone()[0]
    test_id = _generated_test_item(conn, asset_id)

    result = promote(conn, test_id, channel_id=channel_id, author="operator")

    assert result.took_slot_from == live
    assert (
        conn.execute(
            "SELECT planned_for FROM content_items WHERE id = %s", (gone,)
        ).fetchone()[0]
        == was
    )


# ----------------------------------------------------------- dashboard ---


def test_the_tab_lists_tests_with_what_they_look_like(clean_b5_tables):
    """
    The operator's question is "what does it look like", and an item id does
    not answer it -- so the listing carries the artifact and the caption.
    """
    conn = clean_b5_tables
    asset_id = _asset(conn, "tc-listing")
    # `promotable=False` so this test owns the only variant. The default
    # fixture now makes one with lineage, and two selected variants on one item
    # is a shape `list_test_items` LEFT JOINs into two rows -- which would be
    # this test failing on the fixture rather than on the listing.
    item_id = _generated_test_item(conn, asset_id, promotable=False)
    conn.execute(
        "INSERT INTO content_variants (content_item_id, label, asset_path, "
        "caption_text, is_selected) VALUES (%s, 'v1', %s, %s, TRUE)",
        (item_id, "C:/tmp/render.jpg", "a caption"),
    )

    listed = list_test_items(conn, asset_id=asset_id)

    assert [r["content_item_id"] for r in listed] == [item_id]
    assert listed[0]["asset_path"] == "C:/tmp/render.jpg"
    assert listed[0]["caption"] == "a caption"
    assert listed[0]["ready"] is True


def test_the_tab_does_not_list_real_posts(clean_b5_tables):
    conn = clean_b5_tables
    asset_id = _asset(conn, "tc-real")
    # No channel needed: this asserts the LISTING excludes real posts, which
    # has nothing to do with slots.
    _scheduled(conn, asset_id, days=1)

    assert list_test_items(conn, asset_id=asset_id) == []


def test_the_listing_works_with_no_asset_filter(clean_b5_tables):
    """
    THE CALL EVERY OTHER TEST HERE SKIPS, and the one the dashboard makes.

    `list_test_items(conn)` with no asset scopes to the whole portfolio, and
    its `%s IS NULL` arm gave Postgres nothing to infer a type from:

        psycopg.errors.IndeterminateDatatype: could not determine data type
        of parameter $1

    Eleven tests were green against a query that could not run, because every
    one of them passed a real asset_id. The route passes None.
    """
    conn = clean_b5_tables
    asset_id = _asset(conn, "tc-portfolio")
    item_id = _generated_test_item(conn, asset_id)

    listed = list_test_items(conn)

    assert item_id in [r["content_item_id"] for r in listed]


# ---------------------------------------------------------------------------
# A half-built post never takes a slot from a finished one
# ---------------------------------------------------------------------------


def test_an_unpublishable_test_post_is_refused_promotion(clean_b5_tables):
    """
    THE INCIDENT THIS PREVENTS, 2026-09-24.

    Twenty-four approved test posts were promoted into the live ClickBid
    schedule. Every one had `generation_job_id IS NULL`, no
    `content_attributes` row and no tactic, so every one would have been
    refused -- by D-50 at the publish tick and by `load_direction` at
    generation -- and each had DISPLACED a post that could publish. The
    calendar looked full for four weeks and was full of nothing.

    The check belongs at promotion and nowhere else: a test post is allowed to
    be half-built, that is what the tab is for. What must not happen is a
    half-built post taking a finished post's slot.
    """
    conn = clean_b5_tables
    asset_id = _asset(conn)
    channel_id = _channel(conn, asset_id)
    _scheduled(conn, asset_id, days=3, channel_id=channel_id)
    bare = _generated_test_item(
        conn, asset_id, channel_id=channel_id, promotable=False
    )

    with pytest.raises(NotPromotable) as excinfo:
        promote(conn, bare, channel_id=channel_id, author="operator")

    # The message NAMES what is missing, because each gap has a different fix
    # and the operator is the one who has to choose it.
    message = str(excinfo.value)
    assert "generation_jobs lineage" in message
    assert "content_attributes" in message
