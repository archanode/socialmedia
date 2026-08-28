"""
WR-07: the operator verb that makes a pending publish marker resolvable.

Why this file exists
--------------------
Three facts composed into a dead end. `ZernioPublisher` implements no
`published_post_id` probe by design (02-04: Zernio documents no read surface
keyed on a caller-supplied reference, and a probe built on the analytics
endpoint would answer a different question). `publish_item(..., attempts=None)`
-- the recovery entry point -- has no production caller. And `_fail_channel`
deliberately leaves the marker, because a timeout is a request that may well
have landed.

So the ordinary case, a channel that times out, left a `write_ahead_intents` row
that nothing would ever look at again. `ops/health._stale_intents` reported
`intent.stale` for it on every sweep, forever, and the `NeedsOperator` message
said "an operator must resolve it" without naming a command -- unlike
`ops/record_probe` and `connectors/tiktok_oauth`, which both print the exact
invocation. Within a week the operator learns to ignore `intent.stale`, which is
the alert-fatigue failure D-43 spends a paragraph guarding against elsewhere in
this same phase.

What the command may and may not do
-----------------------------------
It records what the OPERATOR OBSERVED. It never asks the platform and never
guesses: the whole reason the marker is stuck is that nobody can ask. That makes
`--evidence` mandatory in the same way `ops/record_probe` makes it mandatory --
an unevidenced resolution is the `[M]`-laundered-into-fact failure this project
is most likely to die of, arriving through the operator instead of the model.
"""

from __future__ import annotations

import pytest

from db.outbox import begin_intent, pending_intents
from ops import publish_recover
from publish.guard import idempotency_key_for
from publish.orchestrator import KIND

pytestmark = pytest.mark.usefixtures("clean_b5_tables")

POST_ID = "17912345678901234"
EVIDENCE = (
    "opened instagram.com/p/Cx7 in a logged-out window on 2026-08-28; the post "
    "is live and the caption matches"
)


def seed_target(conn) -> tuple[int, int]:
    """
    A real (content_item, channel) pair, because publications has real FKs.

    Seeded rather than faked with arbitrary integers: the FK is part of what the
    command must satisfy, and a test that routed around it would prove the SQL
    parses, not that it can run.
    """
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, %s) "
        "ON CONFLICT (slug) DO UPDATE SET name = EXCLUDED.name RETURNING id",
        ("recover-asset", "Recover Asset", "active"),
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, %s, %s, %s) RETURNING id",
        (asset_id, "instagram", "@recover_ig", "active"),
    ).fetchone()[0]
    content_item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) VALUES (%s, %s, %s) "
        "RETURNING id",
        (asset_id, "image", "approved"),
    ).fetchone()[0]
    return content_item_id, channel_id


def _stuck_marker(conn, content_item_id: int, channel_id: int) -> str:
    """A pending publish marker of exactly the shape a timeout leaves behind."""
    return begin_intent(
        conn, KIND, idempotency_key_for(content_item_id, channel_id)
    )


def _publication(conn, content_item_id: int, channel_id: int):
    return conn.execute(
        "SELECT platform_post_id, ai_disclosed, status, error FROM publications "
        "WHERE content_item_id = %s AND channel_id = %s",
        (content_item_id, channel_id),
    ).fetchone()


def _events(conn, category):
    return [
        row[0]
        for row in conn.execute(
            "SELECT detail FROM events WHERE category = %s ORDER BY id", (category,)
        ).fetchall()
    ]


def test_resolving_published_records_the_post_id_and_clears_the_marker(clean_b5_tables):
    """The operator looked, the post is there, and now the system agrees."""
    conn = clean_b5_tables
    item, channel = seed_target(conn)
    _stuck_marker(conn, item, channel)

    rc = publish_recover.main(
        [
            "--content-item", str(item),
            "--channel", str(channel),
            "--resolve", "published",
            "--post-id", POST_ID,
            "--evidence", EVIDENCE,
        ],
        conn=conn,
    )

    assert rc == 0
    assert pending_intents(conn, KIND) == []
    assert _publication(conn, item, channel) == (POST_ID, True, "published", None)

    detail = _events(conn, "publish.recovered")[0]
    assert detail["resolution"] == "published"
    assert detail["evidence"] == EVIDENCE
    assert detail["platform_post_id"] == POST_ID


def test_resolving_not_published_leaves_a_failed_row_the_operator_can_retry(
    clean_b5_tables,
):
    """
    The other answer. A `failed` row rather than no row: the attempt happened
    and the forensic log should say so, and `_apply_publication`'s upsert turns
    it into `published` if a later attempt succeeds.
    """
    conn = clean_b5_tables
    item, channel = seed_target(conn)
    _stuck_marker(conn, item, channel)

    rc = publish_recover.main(
        [
            "--content-item", str(item),
            "--channel", str(channel),
            "--resolve", "not-published",
            "--evidence", "the account's feed shows nothing at that timestamp",
        ],
        conn=conn,
    )

    assert rc == 0
    assert pending_intents(conn, KIND) == []
    row = _publication(conn, item, channel)
    assert row[2] == "failed"
    assert "operator" in row[3]


def test_published_without_a_post_id_is_refused():
    """
    "It published" with no id is not a resolution -- it is the same unknown
    state with more confidence attached, and it would write a publications row
    that cannot be reconciled with anything.
    """
    with pytest.raises(SystemExit):
        publish_recover.main(
            ["--content-item", "1", "--channel", "1", "--resolve", "published",
             "--evidence", "saw it"]
        )


def test_evidence_is_mandatory():
    """
    Same rule `ops/record_probe` enforces, for the same reason: a resolution
    nobody has to justify is a resolution somebody makes to silence an alert.
    """
    with pytest.raises(SystemExit):
        publish_recover.main(
            ["--content-item", "1", "--channel", "1", "--resolve", "not-published"]
        )


def test_resolving_a_marker_that_does_not_exist_changes_nothing(clean_b5_tables):
    """
    Fail closed and write nothing. An operator who mistypes the channel must not
    get a publications row for a publish that was never attempted -- that row
    would then satisfy REQ-001's already-published guard and permanently block
    the real publish.
    """
    conn = clean_b5_tables
    item, channel = seed_target(conn)
    _stuck_marker(conn, item, channel)

    rc = publish_recover.main(
        ["--content-item", str(item), "--channel", str(channel + 5000),
         "--resolve", "published", "--post-id", POST_ID, "--evidence", EVIDENCE],
        conn=conn,
    )

    assert rc != 0
    assert _publication(conn, item, channel + 5000) is None
    assert len(pending_intents(conn, KIND)) == 1, "the real marker was touched"


def test_list_shows_pending_markers_with_the_command_to_resolve_them(
    clean_b5_tables, capsys
):
    """
    The listing is half the fix. A stuck marker the operator cannot NAME is not
    much better than one they cannot resolve.
    """
    conn = clean_b5_tables
    item, channel = seed_target(conn)
    _stuck_marker(conn, item, channel)

    rc = publish_recover.main(["--list"], conn=conn)
    out = capsys.readouterr().out

    assert rc == 0
    assert str(item) in out
    assert str(channel) in out
    assert "--resolve" in out, "the listing must show how to act on what it lists"
