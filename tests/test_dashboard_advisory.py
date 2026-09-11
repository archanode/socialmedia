"""
The Advisory surface: what the synthetic audience said, and why.

Operator, 2026-09-11: "add to the dashboard a tab called Advisory, in it i want
to see the feedback from the Sandbox synthetic users to each post, their
recommended and if they advised to block it or whatever feedback."

WHY THE REASONS ARE THE POINT, and not the score
--------------------------------------------------
This page earned its keep the day it was built. The first video generated was
rejected by all fifteen personas at mean rank 0.11, and that was reported to the
operator as the panel catching a defect the five QA gates had missed. The first
render of this page showed what the personas had actually written: "I cannot
view MP4 video files, so I have no idea what this post is about."

The panel was BLIND, not critical -- it had been handed an mp4 it could not
open. An aggregate score is a number you can believe anything about; the reasons
underneath it are the only thing that says whether it means what you think.

WHAT THESE TESTS GUARD
------------------------
* DEDUPLICATION. A resumed stage writes a second set of persona rows, and
  averaging over both would double-count and report a panel size that never
  existed.
* ADVISORY IS NOT BLOCKING. The panel rejects on a majority and stops a post
  only on unanimity, only on video. Conflating them would make the sandbox look
  far more powerful than it is.
* THE REASON TRAVELS. A row with a verdict and no reason is the state this page
  exists to make impossible to miss.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from dashboard.app import app
from dashboard.routes import advisory as advisory_route
from ops.reporting import sandbox_advisory_rows


@pytest.fixture()
def judged(clean_b5_tables, clean_ops_tables, db_conn):
    """One variant judged TWICE by a three-persona panel, plus its aggregate."""
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('advisory-test', 'Advisory Test', 'hobby', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    item_id = db_conn.execute(
        "INSERT INTO content_items (asset_id, kind, status) "
        "VALUES (%s, 'video', 'generated') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    variant_id = db_conn.execute(
        "INSERT INTO content_variants (content_item_id, label, asset_path, "
        "caption_text, is_selected, qa_json) "
        "VALUES (%s, 'v1', '/tmp/x.mp4', 'a caption', false, %s) RETURNING id",
        (item_id, json.dumps({"sandbox_block": {"blocked": True, "lane": "video"}})),
    ).fetchone()[0]

    def persona_row(ordinal, verdict, score, reason, *, version):
        db_conn.execute(
            "INSERT INTO sandbox_verdicts (content_variant_id, persona_version, "
            "persona_ordinal, verdict, rank_score, provenance, detail_json) "
            "VALUES (%s, %s, %s, %s, %s, 'sandbox', %s)",
            (
                variant_id,
                version,
                ordinal,
                verdict,
                score,
                json.dumps({"reason": reason, "persona": {"interest": "cards"}}),
            ),
        )

    # FIRST attempt -- the stage died partway and these are stale.
    for ordinal in range(3):
        persona_row(ordinal, "accept", 0.9, "stale first attempt", version="v1")
    # SECOND attempt -- what the panel actually finished with.
    for ordinal in range(3):
        persona_row(ordinal, "reject", 0.1, f"could not see it #{ordinal}", version="v1")

    db_conn.execute(
        "INSERT INTO sandbox_verdicts (content_variant_id, persona_version, "
        "persona_ordinal, verdict, rank_score, provenance) "
        "VALUES (%s, 'v1', NULL, 'reject', 0.1, 'sandbox')",
        (variant_id,),
    )
    db_conn.commit()
    return {"asset_id": asset_id, "item_id": item_id, "variant_id": variant_id}


def test_a_rejudged_variant_is_deduplicated_to_the_newest_verdicts(judged, db_conn):
    """
    Six persona rows, three personas. Averaging both sets would double-count and
    report a panel of six that never existed.
    """
    rows = sandbox_advisory_rows(db_conn, asset_id=judged["asset_id"])
    assert len(rows) == 1
    post = rows[0]
    assert post["n_personas"] == 3, post["personas"]
    assert post["n_reject"] == 3
    # The NEWEST verdict per persona, not the stale accept.
    assert all(p["verdict"] == "reject" for p in post["personas"])
    assert all("could not see it" in p["reason"] for p in post["personas"])


def test_the_page_says_a_variant_was_judged_more_than_once(judged, db_conn):
    """
    The duplication is surfaced, not silently resolved. It is the visible edge
    of a crash, and a reader comparing panel sizes would otherwise find numbers
    that do not add up.
    """
    context = advisory_route.advisory_context(db_conn, asset_id=judged["asset_id"])
    assert context["rejudged_count"] == 1
    assert sandbox_advisory_rows(db_conn, asset_id=judged["asset_id"])[0]["attempts"] == 2


def test_blocked_and_rejected_are_counted_apart(judged, db_conn):
    """
    The panel rejects on a MAJORITY and blocks only on UNANIMITY, video only.
    Reporting one as the other would make the sandbox look far more powerful
    than it is.
    """
    context = advisory_route.advisory_context(db_conn, asset_id=judged["asset_id"])
    assert context["rejected_count"] == 1
    assert context["blocked_count"] == 1
    # And the block is read from qa_json rather than inferred from the verdict.
    assert sandbox_advisory_rows(db_conn, asset_id=judged["asset_id"])[0]["blocked"]


def test_every_persona_reason_reaches_the_page(judged):
    """
    The reasons ARE the page. A score with no reasons under it is exactly what
    let a blind panel read as a critical one for a day.
    """
    client = TestClient(app)
    response = client.get(f"/advisory?asset_id={judged['asset_id']}")
    assert response.status_code == 200
    for ordinal in range(3):
        assert f"could not see it #{ordinal}" in response.text
    # The stale attempt must NOT be rendered.
    assert "stale first attempt" not in response.text


def test_a_blocked_post_is_visually_distinct(judged):
    client = TestClient(app)
    response = client.get(f"/advisory?asset_id={judged['asset_id']}")
    assert "advisory-blocked" in response.text


def test_an_unknown_asset_degrades_to_the_portfolio():
    client = TestClient(app)
    for bad in ("999999", "not-a-number", ""):
        assert client.get(f"/advisory?asset_id={bad}").status_code == 200


def test_the_advisory_route_declares_no_state_changing_verb():
    """
    Read-only, structurally. Scanned over the AST rather than the source text --
    the module's docstring names what it does not do, and a module has to be
    able to do that.
    """
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(advisory_route))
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
