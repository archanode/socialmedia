"""
The Facebook group share queue (`publish/share_queue.py`, migration 039).

Two halves. The rotation, the card and the callback parser are pure and tested
without a database: they are where the operator's caps live (2 groups per post,
4 Page shares a day, 5-day cooldown per group URL across brands), and a cap that
is only tested through a live tick is a cap nobody notices breaking. The
outcome writes and the tick step run against the suite database.

And the tripwire the plan asked for: nothing in the share path may drive a
browser or call a Graph group-feed endpoint. REQ-003 and Meta's Terms, enforced
by absence.
"""

from __future__ import annotations

import datetime as dt
import pathlib

import pytest

from connectors.fakes.fake_notification import FakeNotificationPort
from publish import share_queue as sq
from publish.orchestrator import _parse_decision_callback, drain_operator_decisions

NOW = dt.datetime(2026, 10, 29, 12, 0, tzinfo=dt.timezone.utc)  # a Thursday, weekday 3
REPO = pathlib.Path(__file__).resolve().parents[1]


def group(gid: int, *, url: str | None = None, status: str = "joined",
          rule: str | None = "allowed", last: dt.datetime | None = None,
          week: int = 0, cap: int = 2) -> sq.GroupCandidate:
    return sq.GroupCandidate(
        id=gid, name=f"G{gid}", url=url or f"https://www.facebook.com/groups/g{gid}/",
        status=status, promo_rule=rule, weekly_cap=cap, last_shared_at=last,
        shares_last_7d=week,
    )


# ---------------------------------------------------------------------------
# The rotation
# ---------------------------------------------------------------------------


def test_only_joined_groups_whose_rule_allows_today_are_chosen():
    chosen = sq.choose_groups(
        1,
        [group(1, status="candidate"), group(2, status="approved"), group(3, rule=None),
         group(4, rule="not_allowed"), group(5, rule="promo_day:0"), group(6, rule="promo_day:3"),
         group(7, rule="approval_required")],
        now=NOW, page_shares_today=0,
    )
    assert {g.id for g in chosen} == {6, 7}


def test_a_post_goes_to_at_most_two_groups():
    chosen = sq.choose_groups(1, [group(i) for i in range(1, 6)], now=NOW, page_shares_today=0)
    assert len(chosen) == sq.GROUPS_PER_POST == 2


def test_the_page_daily_cap_limits_slots():
    groups = [group(i) for i in range(1, 6)]
    assert len(sq.choose_groups(1, groups, now=NOW, page_shares_today=3)) == 1
    assert sq.choose_groups(1, groups, now=NOW, page_shares_today=4) == []


def test_the_cooldown_is_five_days():
    inside = group(1, last=NOW - dt.timedelta(days=4, hours=23))
    outside = group(2, last=NOW - dt.timedelta(days=5, minutes=1))
    assert [g.id for g in sq.choose_groups(1, [inside, outside], now=NOW, page_shares_today=0)] == [2]


def test_the_weekly_cap_is_honoured():
    assert sq.choose_groups(1, [group(1, week=1, cap=1)], now=NOW, page_shares_today=0) == []


def test_least_recently_shared_first_and_never_shared_before_all():
    old = group(1, last=NOW - dt.timedelta(days=30))
    older = group(2, last=NOW - dt.timedelta(days=60))
    never = group(3)
    assert [g.id for g in sq.choose_groups(1, [old, older, never], now=NOW, page_shares_today=0)] == [3, 2]


def test_the_rotation_is_deterministic_and_one_url_counts_once():
    same = "https://www.facebook.com/groups/shared/"
    groups = [group(1, url=same), group(2, url=same), group(3)]
    first = sq.choose_groups(9, groups, now=NOW, page_shares_today=0)
    assert first == sq.choose_groups(9, list(reversed(groups)), now=NOW, page_shares_today=0)
    assert len({g.url for g in first}) == len(first)


# ---------------------------------------------------------------------------
# The card and its callbacks
# ---------------------------------------------------------------------------


def test_share_callbacks_parse_and_never_collide_with_approvals():
    assert sq.parse_share_callback("share_done:12") == ("shared", 12)
    assert sq.parse_share_callback("share_skip:3") == ("skipped", 3)
    assert sq.parse_share_callback("share_declined:4") == ("declined", 4)
    assert sq.parse_share_callback("approve:12") is None
    assert sq.parse_share_callback("share_done:x") is None
    for verb in sq.SHARE_VERBS:
        assert _parse_decision_callback(f"{verb}:1") is None


def test_the_card_has_one_tap_copy_and_three_answers():
    text, markup = sq.build_share_card(
        task_id=7, brand="Blitzmate", group_name="Chess <Club>",
        group_url="https://www.facebook.com/groups/c/", post_url="https://www.facebook.com/1_2",
        intro_text="Blitz fans: a 60-second puzzle. Made with AI.",
    )
    assert "Chess &lt;Club&gt;" in text and "<Club>" not in text
    rows = markup["inline_keyboard"]
    assert rows[0][0]["copy_text"]["text"] == "Blitz fans: a 60-second puzzle. Made with AI."
    assert {b.get("url") for b in rows[1]} == {"https://www.facebook.com/1_2", "https://www.facebook.com/groups/c/"}
    assert [b["callback_data"] for b in rows[2]] == ["share_done:7", "share_skip:7", "share_declined:7"]
    assert all(len(b["callback_data"].encode()) <= 64 for b in rows[2])


def test_a_card_without_an_intro_has_no_copy_button():
    _text, markup = sq.build_share_card(
        task_id=1, brand="b", group_name="g", group_url="https://www.facebook.com/groups/g/",
        post_url="https://www.facebook.com/1", intro_text=None,
    )
    assert not any("copy_text" in b for row in markup["inline_keyboard"] for b in row)


# ---------------------------------------------------------------------------
# REQ-003 by absence
# ---------------------------------------------------------------------------


def test_the_share_path_drives_no_browser_and_calls_no_group_endpoint():
    files = [
        REPO / "publish" / "share_queue.py",
        REPO / "dashboard" / "routes" / "shares.py",
        REPO / "ops" / "seed_share_groups.py",
    ]
    forbidden = ("playwright", "selenium", "nodriver", "zendriver", "camoufox",
                 "pyppeteer", "publish_to_groups", "/feed", "graph.facebook.com")
    for path in files:
        source = path.read_text(encoding="utf-8").lower()
        code = "\n".join(
            line for line in source.splitlines() if not line.lstrip().startswith("#")
        )
        # The module docstring names the rejected tools to say why; strip it.
        if code.lstrip().startswith('"""'):
            code = code.split('"""', 2)[2]
        for word in forbidden:
            assert word not in code, f"{path.name} mentions {word!r}"


# ---------------------------------------------------------------------------
# Against the database
# ---------------------------------------------------------------------------


def _seed(conn, *, slug: str = "share-asset", groups: int = 1, rule: str = "allowed",
          hours_ago: float = 1.0) -> dict:
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') RETURNING id",
        (slug, slug.title()),
    ).fetchone()[0]
    channel_id = conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, status) "
        "VALUES (%s, 'facebook', %s, 'active') RETURNING id",
        (asset_id, f"@{slug}"),
    ).fetchone()[0]
    conn.execute(
        "INSERT INTO accounts (channel_id, credential_ref, status) VALUES (%s, 'acct', 'active')",
        (channel_id,),
    )
    item_id = conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) VALUES (%s, 'image', 'published') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    pub_id = conn.execute(
        "INSERT INTO publications (content_item_id, channel_id, idempotency_key, platform_post_id, "
        "ai_disclosed, status, published_at) VALUES (%s, %s, %s, 'zid', true, 'published', now() - %s) "
        "RETURNING id",
        (item_id, channel_id, f"{item_id}:{channel_id}", dt.timedelta(hours=hours_ago)),
    ).fetchone()[0]
    group_ids = [
        conn.execute(
            "INSERT INTO share_groups (asset_id, name, url, status, promo_rule) "
            "VALUES (%s, %s, %s, 'joined', %s) RETURNING id",
            (asset_id, f"Group {i}", f"https://www.facebook.com/groups/{slug}{i}/", rule),
        ).fetchone()[0]
        for i in range(groups)
    ]
    return {"asset_id": asset_id, "publication_id": pub_id, "group_ids": group_ids}


def _run(conn, seeded, notifier, **kw):
    return sq.run_share_queue(
        conn, seeded["asset_id"], notifier=notifier, now=dt.datetime.now(dt.timezone.utc),
        post_url_for=lambda pub: "https://www.facebook.com/123_456",
        intro_for=lambda conn, **k: f"For {k['group_name']}: worth a look. Made with AI.",
        **kw,
    )


def test_a_fresh_post_gets_tasks_and_cards(clean_b5_tables):
    conn = clean_b5_tables
    seeded = _seed(conn, groups=3)
    notifier = FakeNotificationPort()
    result = _run(conn, seeded, notifier)
    assert len(result["created"]) == 2
    assert result["carded"] == result["created"]
    cards = [c for c in notifier.calls if c["method"] == "send_buttons"]
    assert len(cards) == 2
    # A second tick creates nothing new and re-cards nothing.
    again = _run(conn, seeded, notifier)
    assert again["created"] == [] and again["carded"] == []


def test_a_stale_post_and_an_unchecked_rule_get_nothing(clean_b5_tables):
    conn = clean_b5_tables
    stale = _seed(conn, slug="stale", hours_ago=30)
    assert _run(conn, stale, FakeNotificationPort())["created"] == []
    unchecked = _seed(conn, slug="unchecked")
    conn.execute("UPDATE share_groups SET promo_rule = NULL WHERE asset_id = %s", (unchecked["asset_id"],))
    assert _run(conn, unchecked, FakeNotificationPort())["created"] == []


def test_shared_marks_the_publication_and_a_second_tap_changes_nothing(clean_b5_tables):
    conn = clean_b5_tables
    seeded = _seed(conn)
    task_id = _run(conn, seeded, FakeNotificationPort())["created"][0]
    assert sq.record_share_outcome(conn, task_id, "shared", via="telegram") == "Marked shared ✓"
    assert sq.record_share_outcome(conn, task_id, "skipped", via="telegram") == "Already recorded"
    marked = conn.execute(
        "SELECT shared_to_groups_at FROM publications WHERE id = %s", (seeded["publication_id"],)
    ).fetchone()[0]
    assert marked is not None


def test_a_decline_pauses_the_group(clean_b5_tables):
    conn = clean_b5_tables
    seeded = _seed(conn)
    task_id = _run(conn, seeded, FakeNotificationPort())["created"][0]
    sq.record_share_outcome(conn, task_id, "declined", via="dashboard")
    status = conn.execute(
        "SELECT status FROM share_groups WHERE id = %s", (seeded["group_ids"][0],)
    ).fetchone()[0]
    assert status == "paused"


def test_a_late_share_on_an_expired_task_is_still_recorded(clean_b5_tables):
    conn = clean_b5_tables
    seeded = _seed(conn)
    task_id = _run(conn, seeded, FakeNotificationPort())["created"][0]
    conn.execute("UPDATE share_tasks SET expires_at = now() - interval '1 minute' WHERE id = %s", (task_id,))
    assert sq.expire_stale_tasks(conn) == 1
    assert sq.record_share_outcome(conn, task_id, "skipped", via="telegram") == "Already recorded"
    assert sq.record_share_outcome(conn, task_id, "shared", via="telegram") == "Marked shared ✓"


def test_the_drain_applies_a_share_tap_from_the_operator_only(clean_b5_tables):
    conn = clean_b5_tables
    seeded = _seed(conn)
    task_id = _run(conn, seeded, FakeNotificationPort())["created"][0]
    notifier = FakeNotificationPort()
    notifier._pending_updates = [
        {"update_id": 1, "callback_query": {"id": "cb1", "data": f"share_done:{task_id}",
                                            "message": {"chat": {"id": 999}}}},
        {"update_id": 2, "callback_query": {"id": "cb2", "data": f"share_done:{task_id}",
                                            "message": {"chat": {"id": notifier.operator_chat}}}},
    ]
    drain_operator_decisions(conn, notifier)
    status = conn.execute("SELECT status FROM share_tasks WHERE id = %s", (task_id,)).fetchone()[0]
    assert status == "shared"
    answers = [c for c in notifier.calls if c["method"] == "answer_callback_query"]
    assert [a["callback_query_id"] for a in answers] == ["cb2"]


def test_the_cooldown_spans_brands_sharing_one_group(clean_b5_tables):
    conn = clean_b5_tables
    first = _seed(conn, slug="brand-a")
    second = _seed(conn, slug="brand-b", groups=0)
    url = conn.execute("SELECT url FROM share_groups WHERE id = %s", (first["group_ids"][0],)).fetchone()[0]
    conn.execute(
        "INSERT INTO share_groups (asset_id, name, url, status, promo_rule) "
        "VALUES (%s, 'Same group', %s, 'joined', 'allowed')",
        (second["asset_id"], url),
    )
    assert len(_run(conn, first, FakeNotificationPort())["created"]) == 1
    assert _run(conn, second, FakeNotificationPort())["created"] == []


def test_write_intro_carries_the_disclosure_and_ledgers_the_call(clean_b5_tables):
    conn = clean_b5_tables
    seeded = _seed(conn)
    text = sq.write_intro(
        conn, asset_id=seeded["asset_id"], asset_slug="word-match",
        group_name="Scrabble fans",
        caption="Two players, one board, sixty seconds.",
        model_call=lambda prompt, schema: schema(intro="Quick duel for word lovers between turns."),
    )
    assert text is not None and "made with ai" in text.lower()
    assert len(text) <= sq.COPY_TEXT_LIMIT
    rows = conn.execute(
        "SELECT count(*) FROM cost_ledger WHERE asset_id = %s AND ref_id = 'share_intro'",
        (seeded["asset_id"],),
    ).fetchone()[0]
    assert rows == 1


def test_a_failed_intro_is_none_not_an_exception(clean_b5_tables):
    conn = clean_b5_tables
    seeded = _seed(conn)

    def boom(prompt, schema):
        raise RuntimeError("model down")

    assert sq.write_intro(
        conn, asset_id=seeded["asset_id"], asset_slug="word-match",
        group_name="g", caption="c", model_call=boom,
    ) is None


@pytest.mark.parametrize("rule,weekday,ok", [
    ("allowed", 0, True), ("approval_required", 6, True), ("not_allowed", 1, False),
    (None, 1, False), ("promo_day:2", 2, True), ("promo_day:2", 3, False),
])
def test_rule_allows_today(rule, weekday, ok):
    assert sq.rule_allows_today(rule, weekday) is ok


# ---------------------------------------------------------------------------
# The dashboard page
# ---------------------------------------------------------------------------


def test_the_shares_page_renders_tasks_and_roster_and_marks_a_group_joined(clean_b5_tables):
    from fastapi.testclient import TestClient

    from dashboard.app import app
    from dashboard.auth import csrf_token

    conn = clean_b5_tables
    seeded = _seed(conn)
    _run(conn, seeded, FakeNotificationPort())
    gid = conn.execute(
        "INSERT INTO share_groups (asset_id, name, url) VALUES (%s, 'New one', "
        "'https://www.facebook.com/groups/newone/') RETURNING id",
        (seeded["asset_id"],),
    ).fetchone()[0]
    client = TestClient(app)
    page = client.get("/shares")
    assert page.status_code == 200
    assert "Copy intro" in page.text and "New one" in page.text

    headers = {"X-CSRF-Token": csrf_token()}
    refused = client.post(f"/shares/groups/{gid}", data={"status": "joined"}, headers=headers)
    assert "promotion rule first" in refused.text
    ok = client.post(f"/shares/groups/{gid}", data={"status": "joined", "promo_rule": "allowed"},
                     headers=headers)
    assert ok.status_code == 200
    assert conn.execute("SELECT status FROM share_groups WHERE id = %s", (gid,)).fetchone()[0] == "joined"


def test_share_routes_refuse_without_csrf(clean_b5_tables):
    from fastapi.testclient import TestClient

    from dashboard.app import app

    client = TestClient(app)
    assert client.post("/shares/tasks/1/share_done").status_code == 403
    assert client.post("/shares/groups/1", data={"status": "joined"}).status_code == 403
