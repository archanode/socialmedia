"""
The Strategy surface: what the cascade decided, and who stopped it.

Named as missing in HANDOFF for three days -- "there is no page showing what the
CMO wrote, the hypotheses in it, or the critics' verdicts".

WHAT THESE TESTS GUARD
------------------------
* THE RUN IS THE UNIT. A cascade is one decision at four levels. Listing
  `strategies` flat reads as eight strategies where there have been two
  cascades, and hides which level narrowed what.
* BLOCKED, UNREVIEWED AND APPROVED ARE THREE STATES. The first two both leave
  every level at `draft` and mean opposite things about whether anybody looked --
  the same distinction `dashboard/routes/health.py` exists to keep.
* THE OBJECTIONS REACH THE PAGE. They live in `pipeline_stages.output_json`, and
  until this page the only way to read why nothing activated was to query JSON
  by hand.
* NO ACTIVATION BUTTON. `strategy/cascade.py::activate_strategy` owns REQ-005's
  boundary; a promote button here would put the governance model behind a click.
"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from dashboard.app import app
from dashboard.routes import strategy as strategy_route
from ops.reporting import strategy_cascade_rows


@pytest.fixture()
def cascade(clean_b5_tables, clean_ops_tables, db_conn):
    """One blocked cascade: four levels, one run, two objections."""
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('strategy-view-test', 'Strategy View Test', 'hobby', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    db_conn.execute("DELETE FROM strategies WHERE asset_id = %s", (asset_id,))
    channel_id = db_conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, follower_tier, "
        "autonomy_level, status) VALUES (%s, 'instagram', '@strategy_view', "
        "'nano', 'gated', 'active') RETURNING id",
        (asset_id,),
    ).fetchone()[0]

    run_id = db_conn.execute(
        "INSERT INTO pipeline_runs (asset_id, pipeline_type, status) "
        "VALUES (%s, 'strategy', 'completed') RETURNING id",
        (asset_id,),
    ).fetchone()[0]

    hypothesis = [
        {
            "claim": "a testable claim",
            "target_kpi": "composite_score",
            "predicted_direction": "increase",
            "threshold": 0.5,
            "evaluation_window_days": 30,
            "baseline_ref": "own trailing cohort",
        }
    ]
    for level, channel, agent in (
        ("portfolio", None, "cmo"),
        ("asset", None, "smm"),
        ("channel", channel_id, "smm"),
    ):
        db_conn.execute(
            "INSERT INTO strategies (asset_id, channel_id, level, version, "
            "constraints_json, hypotheses_json, status, created_by_agent, "
            "evidence_refs, run_id) "
            "VALUES (%s, %s, %s, 1, %s, %s, 'draft', %s, %s, %s)",
            (
                asset_id,
                channel,
                level,
                json.dumps({"copy": {"tone": "warm"}, "posts_per_week": 3}),
                json.dumps(hypothesis),
                agent,
                json.dumps([]),
                run_id,
            ),
        )

    stage_id = db_conn.execute(
        "INSERT INTO pipeline_stages (run_id, stage_name, status, output_json) "
        "VALUES (%s, 'strategy_critique', 'completed', %s) RETURNING id",
        (
            run_id,
            json.dumps(
                {
                    "verdicts": [
                        {"agent_role": "copywriter", "approves": True, "conflicts": []},
                        {
                            "agent_role": "growth_analytics",
                            "approves": False,
                            "conflicts": ["the threshold and the baseline disagree"],
                        },
                        {
                            "agent_role": "designer",
                            "approves": False,
                            "conflicts": ["contrast is not guaranteed anywhere"],
                        },
                    ]
                }
            ),
        ),
    ).fetchone()[0]
    db_conn.commit()
    return {"asset_id": asset_id, "run_id": run_id, "stage_id": stage_id}


def test_a_cascade_is_one_row_not_four(cascade, db_conn):
    """
    The unit is the RUN. Three strategy rows, one cascade.

    Listed flat they read as three independent strategies, which is how somebody
    concludes the system has eight when it has had two.
    """
    runs = strategy_cascade_rows(db_conn, asset_id=cascade["asset_id"])
    assert len(runs) == 1
    assert len(runs[0]["levels"]) == 3
    assert [lv["level"] for lv in runs[0]["levels"]] == ["portfolio", "asset", "channel"]


def test_the_objections_travel_with_the_cascade(cascade, db_conn):
    """
    They live in `pipeline_stages.output_json`, one join away from `strategies`.
    Until this reader the only way to see them was to query JSON by hand.
    """
    run = strategy_cascade_rows(db_conn, asset_id=cascade["asset_id"])[0]
    assert run["approved"] is False
    assert {v["agent_role"] for v in run["blocking"]} == {
        "growth_analytics",
        "designer",
    }
    assert "the threshold and the baseline disagree" in json.dumps(run["blocking"])


def test_unreviewed_is_not_the_same_as_blocked(cascade, db_conn):
    """
    Both leave every level at `draft` and they mean opposite things.

    A page that rendered them the same would report a reviewed rejection that
    never happened -- the distinction `health.py` exists to keep, applied here.
    """
    db_conn.execute(
        "DELETE FROM pipeline_stages WHERE id = %s", (cascade["stage_id"],)
    )
    db_conn.commit()
    run = strategy_cascade_rows(db_conn, asset_id=cascade["asset_id"])[0]
    assert run["approved"] is None, "no critique round must not read as a rejection"
    assert run["blocking"] == []

    context = strategy_route.strategy_context(db_conn, asset_id=cascade["asset_id"])
    assert context["unreviewed_count"] == 1
    assert context["blocked_count"] == 0


def test_the_page_shows_the_objection_text_not_just_a_count(cascade):
    """
    A count tells an operator a cascade was blocked. The TEXT tells them what to
    change, which is the only reason the page is worth opening.
    """
    client = TestClient(app)
    response = client.get(f"/strategy?asset_id={cascade['asset_id']}")
    assert response.status_code == 200
    assert "the threshold and the baseline disagree" in response.text
    assert "contrast is not guaranteed anywhere" in response.text
    assert "a testable claim" in response.text


def test_the_critic_count_is_derived_not_written_into_the_copy(cascade):
    """
    The lede said "five specialists" within an hour of the Designer making it
    six. A number restated in prose goes stale silently.
    """
    from agents.roster import critic_roles

    client = TestClient(app)
    response = client.get(f"/strategy?asset_id={cascade['asset_id']}")
    assert f"{len(critic_roles())} specialists" in response.text


def test_no_activation_button_exists_anywhere_on_this_surface():
    """
    `activate_strategy` owns REQ-005's boundary: no strategy change below the
    evidence threshold. A promote button here would put that behind a click,
    and the whole point of the critique round is that a human cannot wave it
    through from a web page.
    """
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(strategy_route))
    forbidden = {"post", "put", "patch", "delete"}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            call = decorator.func if isinstance(decorator, ast.Call) else decorator
            assert not (
                isinstance(call, ast.Attribute) and call.attr in forbidden
            ), f"{node.name} declares a state-changing verb"

    source = inspect.getsource(strategy_route)
    assert "activate_strategy" not in source.replace(
        "::activate_strategy owns REQ-005's boundary", ""
    )


def test_an_unknown_asset_degrades_to_the_portfolio():
    client = TestClient(app)
    for bad in ("999999", "not-a-number", ""):
        assert client.get(f"/strategy?asset_id={bad}").status_code == 200
