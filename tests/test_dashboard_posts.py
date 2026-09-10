"""
The Posts surface: everything that reached a platform, including what failed.

Asked for by the operator on 2026-09-10 -- "a section titled: Posts, that will
show all the posts that the system is posting" -- the day the first fully
generated posts went out.

What these tests are really guarding
--------------------------------------
* IT COUNTS PUBLICATIONS, NOT PLANS. An item is something the calendar planned
  and most items are plans, so a Posts page built on `content_items` would read
  several times more active than the brand is. Asserted by seeding both and
  checking the planned one does not appear.
* FAILED ROWS RENDER. A page listing only successes reports a clean feed on a
  day when half the attempts failed -- the same lie `health.py` exists to
  prevent, where nothing-found and nothing-checked look identical.
* THE DISCLOSURE FLAG IS SURFACED. REQ-002 is the one thing on this page worth
  shouting about, and a published row with `ai_disclosed` false is a compliance
  problem rather than a display detail.
* IT IS READ-ONLY. `tests/test_dashboard_writer.py` already walks the package
  for writer reach; this file adds the route-shape half.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from dashboard.app import app
from dashboard.routes import posts as posts_route
from ops.reporting import published_post_rows


@pytest.fixture()
def seeded_posts(clean_ops_tables, db_conn):
    """One published post, one failed one, and a planned item that is neither."""
    # Idempotent: `clean_ops_tables` does not truncate `assets`, so a plain
    # INSERT collides on the slug the second time this fixture runs in a
    # session. The id is READ BACK rather than assumed, because conftest
    # truncates with RESTART IDENTITY precisely so "the first asset is id 1"
    # fails on the second run instead of the hundredth.
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('posts-view-test', 'Posts View Test', 'hobby', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    db_conn.execute(
        "DELETE FROM publications WHERE channel_id IN "
        "(SELECT id FROM channels WHERE asset_id = %s)",
        (asset_id,),
    )
    db_conn.execute("DELETE FROM channels WHERE asset_id = %s", (asset_id,))
    db_conn.execute(
        "DELETE FROM content_attributes WHERE content_item_id IN "
        "(SELECT id FROM content_items WHERE asset_id = %s)",
        (asset_id,),
    )
    db_conn.execute(
        "DELETE FROM content_variants WHERE content_item_id IN "
        "(SELECT id FROM content_items WHERE asset_id = %s)",
        (asset_id,),
    )
    db_conn.execute("DELETE FROM content_items WHERE asset_id = %s", (asset_id,))
    channel_id = db_conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, follower_tier, "
        "autonomy_level, status) VALUES (%s, 'instagram', '@posts_view', "
        "'nano', 'gated', 'active') RETURNING id",
        (asset_id,),
    ).fetchone()[0]

    ids = {}
    for label, status, disclosed in (
        ("live", "published", True),
        ("broken", "failed", True),
        ("undisclosed", "published", False),
    ):
        item_id = db_conn.execute(
            "INSERT INTO content_items (asset_id, kind, status) "
            "VALUES (%s, 'image', 'approved') RETURNING id",
            (asset_id,),
        ).fetchone()[0]
        db_conn.execute(
            "INSERT INTO content_variants (content_item_id, label, asset_path, "
            "caption_text, is_selected) VALUES (%s, %s, '/tmp/x.jpg', %s, true)",
            (item_id, label, f"caption for {label}"),
        )
        db_conn.execute(
            "INSERT INTO publications (content_item_id, channel_id, "
            "idempotency_key, platform_post_id, ai_disclosed, status, "
            "published_at) VALUES (%s, %s, %s, %s, %s, %s, now())",
            (
                item_id,
                channel_id,
                f"{item_id}:{channel_id}",
                f"platform-{label}",
                disclosed,
                status,
            ),
        )
        ids[label] = item_id

    # A PLAN, not a post. Nothing published it, so nothing should show it.
    ids["planned"] = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'image', 'planned') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    db_conn.commit()
    return {"asset_id": asset_id, "channel_id": channel_id, "items": ids}


def test_a_planned_item_is_not_a_post(seeded_posts, db_conn):
    """
    The distinction the whole page rests on.

    `content_items` is what the calendar intended; `publications` is what exists
    in the world under the brand's name. Counting the first would report a feed
    that is not there -- on the day this was written the real asset had
    seventeen items and four publications.
    """
    rows = published_post_rows(db_conn, asset_id=seeded_posts["asset_id"])
    shown = {r["content_item_id"] for r in rows}
    assert seeded_posts["items"]["planned"] not in shown
    assert seeded_posts["items"]["live"] in shown


def test_a_failed_publication_is_listed_not_hidden(seeded_posts, db_conn):
    """
    A page of successes only reports a clean feed on a bad day.

    Same class of lie `dashboard/routes/health.py` was built to prevent: an
    absence of failures and an absence of attempts render identically unless
    something makes them differ. Here it is the status.
    """
    rows = published_post_rows(db_conn, asset_id=seeded_posts["asset_id"])
    by_item = {r["content_item_id"]: r for r in rows}
    assert by_item[seeded_posts["items"]["broken"]]["status"] == "failed"

    context = posts_route.posts_context(db_conn, asset_id=seeded_posts["asset_id"])
    assert context["failed_count"] == 1
    assert context["published_count"] == 2


def test_an_undisclosed_published_post_is_counted_for_req_002(
    seeded_posts, db_conn
):
    """
    REQ-002 is the one thing here worth shouting about.

    A published item with no AI disclosure is a compliance failure, not a
    display detail, so the page carries its own count rather than leaving an
    operator to scan a column for it. Counted only for PUBLISHED rows: a failed
    attempt disclosed nothing because it published nothing.
    """
    context = posts_route.posts_context(db_conn, asset_id=seeded_posts["asset_id"])
    assert context["undisclosed_count"] == 1


def test_the_page_renders_and_names_what_it_is_scoped_to(seeded_posts):
    client = TestClient(app)
    response = client.get(f"/posts?asset_id={seeded_posts['asset_id']}")
    assert response.status_code == 200
    assert "Posts View Test" in response.text
    assert "caption for live" in response.text
    # The failed one is on the page, with its status visible.
    assert "post-row--failed" in response.text


def test_an_unknown_asset_degrades_to_the_portfolio_rather_than_erroring():
    """
    T-09-03. `asset_id` is untrusted input from anything on the tailnet, and
    the safe direction for a value this cannot make sense of is the
    portfolio-wide default, never an error page.
    """
    client = TestClient(app)
    for bad in ("999999", "not-a-number", ""):
        assert client.get(f"/posts?asset_id={bad}").status_code == 200


def test_the_posts_route_declares_no_state_changing_verb():
    """
    Read-only, structurally. Asserted over the AST, not the source TEXT.

    The first version of this grepped for "@router.post" and failed
    immediately -- on the module's own docstring, which names all four verbs in
    order to say it has none of them. A module has to be able to NAME the thing
    it forbids, so the scan reads decorators rather than characters. Same
    correction `learning/scorecards.py`'s REQ-007 scan already carries, where
    docstring and `raise` text are excluded so the module may name the tables it
    refuses to write.
    """
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(posts_route))
    forbidden = {"post", "put", "patch", "delete"}
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            call = decorator.func if isinstance(decorator, ast.Call) else decorator
            if isinstance(call, ast.Attribute) and call.attr in forbidden:
                found.add(f"{node.name} -> @router.{call.attr}")
    assert not found, f"a state-changing verb on a read-only surface: {found}"
