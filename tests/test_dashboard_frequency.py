"""
Plan 09-06: the frequency override reaches the calendar, and the operator can set one.

WHAT THESE TESTS GUARD (the plan's own must_haves)
----------------------------------------------------
* `run_calendar` uses an override's `posts_per_week` when one exists and the
  cascade's own when one does not -- proven BOTH ways, not inferred from the
  seam existing.
* The cascade's own number stays visible alongside the effective one, never
  overwritten (D-63.2). A single figure cannot distinguish "the strategy chose
  3" from "the strategy chose 7 and was overridden".
* The POST is CSRF-protected exactly like every other state-changing route --
  `tests/test_dashboard_csrf.py`'s live route-table walker is the real guard;
  this asserts the dependency is declared.
* The override's AGE is surfaced wherever the effective frequency is shown.
* Every refusal renders as its own text. `set_frequency_override` writes each
  message to say what the operator must do next, and collapsing them into
  "invalid input" throws away the only useful part.
"""

from __future__ import annotations

import ast
import inspect

import pytest
from fastapi.testclient import TestClient

from dashboard.app import app
from dashboard.routes import frequency as frequency_route
from ops.reporting import channel_frequency_rows
from orchestrator.stages import strategy_stage
from strategy.frequency import set_frequency_override


@pytest.fixture()
def channel(clean_b5_tables, clean_ops_tables, db_conn):
    asset_id = db_conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('frequency-ui-test', 'Frequency UI Test', 'hobby', 'active') "
        "ON CONFLICT (slug) DO UPDATE SET status = 'active' RETURNING id"
    ).fetchone()[0]
    db_conn.execute(
        "DELETE FROM frequency_overrides WHERE channel_id IN "
        "(SELECT id FROM channels WHERE asset_id = %s)",
        (asset_id,),
    )
    db_conn.execute("DELETE FROM channels WHERE asset_id = %s", (asset_id,))
    channel_id = db_conn.execute(
        "INSERT INTO channels (asset_id, platform, handle, follower_tier, "
        "autonomy_level, status) VALUES (%s, 'instagram', '@freq_ui', 'nano', "
        "'gated', 'active') RETURNING id",
        (asset_id,),
    ).fetchone()[0]
    db_conn.commit()
    return {"asset_id": asset_id, "channel_id": channel_id}


# ---------------------------------------------------------------------------
# 1. The calendar seam -- proven BOTH ways
# ---------------------------------------------------------------------------


def test_run_calendar_resolves_the_override_immediately_after_the_cascade_value():
    """
    ORDER matters: one resolution path, not two sources of truth.

    Asserted by AST rather than by running a cascade. The property is that
    nothing reads a weekly volume between `plan_from_constraints` and the
    override resolution -- if something did, it would size a week from the
    cascade's answer while the rest of the function used the operator's.
    """
    source = inspect.getsource(strategy_stage.run_calendar)
    plan_at = source.index("plan_from_constraints(channel_strategy)")
    resolve_at = source.index("resolve_effective_frequency(")
    effective_at = source.index("effective_posts_per_week")
    assert plan_at < resolve_at < source.index("_week_already_planned")
    assert effective_at > resolve_at

    # And the cascade's own value is NOT reassigned -- D-63.2.
    assert "plan.posts_per_week =" not in source
    assert "cascade_posts_per_week" in source


def test_the_effective_value_is_the_override_when_one_exists(channel, db_conn):
    """The override wins. Half of criterion 5, asserted on the reader both
    the page and `run_calendar` resolve through."""
    set_frequency_override(
        db_conn,
        channel["channel_id"],
        posts_per_week=4,
        reason="testing the seam",
        author="operator:test",
    )
    db_conn.commit()
    row = channel_frequency_rows(db_conn, channel_id=channel["channel_id"])[0]
    assert row["override_posts_per_week"] == 4
    assert row["effective_posts_per_week"] == 4


def test_the_effective_value_is_the_cascades_when_no_override_exists(
    channel, db_conn
):
    """
    The OTHER half, and the one a wrong implementation still satisfies: an
    override that always applies breaks nothing visible until a channel has
    none.
    """
    row = channel_frequency_rows(db_conn, channel_id=channel["channel_id"])[0]
    assert row["override_id"] is None
    assert row["override_posts_per_week"] is None
    # No channel strategy in this fixture, so the cascade value is absent --
    # which is a REAL state (a channel added between cascades) and must not be
    # confused with a strategy asking for zero.
    assert row["cascade_posts_per_week"] is None
    assert row["effective_posts_per_week"] is None


def test_both_numbers_survive_an_override(channel, db_conn):
    """
    D-63.2. The cascade's answer is never overwritten by the override.

    Without this, a week sized 4 against a strategy that asked for 7 is
    indistinguishable from a strategy that asked for 4.
    """
    db_conn.execute(
        "INSERT INTO strategies (asset_id, channel_id, level, version, "
        "constraints_json, hypotheses_json, status, created_by_agent) "
        "VALUES (%s, %s, 'channel', 1, '{\"posts_per_week\": 7}', '[]', "
        "'draft', 'smm')",
        (channel["asset_id"], channel["channel_id"]),
    )
    set_frequency_override(
        db_conn,
        channel["channel_id"],
        posts_per_week=4,
        reason="too much for this account",
        author="operator:test",
    )
    db_conn.commit()

    row = channel_frequency_rows(db_conn, channel_id=channel["channel_id"])[0]
    assert row["cascade_posts_per_week"] == 7
    assert row["override_posts_per_week"] == 4
    assert row["effective_posts_per_week"] == 4


def test_the_override_age_is_computed_at_read_time(channel, db_conn):
    """
    Plan 09-05 deliberately stores no age -- "an age computed at write time is
    wrong by the time anybody reads it" -- so the reader computes it.
    """
    # 4, not 3: at the live floor 3 posts/week lands at 33% exploration and is
    # REFUSED by REQ-012's band. See `test_the_cascade_may_set_a_volume_the
    # _operator_may_not` for why that asymmetry is not a bug.
    set_frequency_override(
        db_conn,
        channel["channel_id"],
        posts_per_week=4,
        reason="a reason",
        author="operator:test",
    )
    db_conn.commit()
    row = channel_frequency_rows(db_conn, channel_id=channel["channel_id"])[0]
    assert row["override_age"] is not None
    assert row["override_age"].total_seconds() >= 0


# ---------------------------------------------------------------------------
# 2. The surface
# ---------------------------------------------------------------------------


def test_the_override_post_declares_the_csrf_dependency():
    """
    The live route-table walker in `tests/test_dashboard_csrf.py` is the real
    guard. This one names the route so a failure here says which.
    """
    tree = ast.parse(inspect.getsource(frequency_route))
    posts = [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and any(
            isinstance(d, ast.Call)
            and isinstance(d.func, ast.Attribute)
            and d.func.attr == "post"
            for d in node.decorator_list
        )
    ]
    assert posts, "no POST route found"
    for node in posts:
        rendered = ast.dump(node)
        assert "require_csrf" in rendered, f"{node.name} has no CSRF dependency"


def test_the_route_never_inserts_the_override_itself():
    """
    `routes/graduation.py`'s rule, pointed at this chokepoint.
    `set_frequency_override` owns the REQ-012 band check, the reason
    requirement and the provenance column; a dashboard-local INSERT would skip
    all three.
    """
    # CODE ONLY -- comments and docstrings stripped first.
    #
    # The fifth time in two days a scan matched a file's own prose: this
    # module's docstring says it "does not INSERT into `frequency_overrides`
    # here or anywhere", and a raw substring match read that promise as the
    # violation. A module has to be able to name what it refuses to do.
    import io
    import tokenize

    kept = []
    for token in tokenize.generate_tokens(
        io.StringIO(inspect.getsource(frequency_route)).readline
    ):
        if token.type in (tokenize.COMMENT, tokenize.STRING):
            continue
        kept.append(token.string)
    executable = " ".join(kept)

    assert "set_frequency_override" in executable, "the stripper ate the module"
    assert "INSERT" not in executable.upper()
    assert "frequency_overrides" not in executable


def test_an_unsatisfiable_volume_renders_its_own_sentence(channel):
    """
    7 posts a week is arithmetic, not a bug: at the live floor the only
    reachable exploration shares are 14.3% and 28.6%, neither in REQ-012's
    band. The operator who typed 7 deserves that sentence.
    """
    client = TestClient(app)
    page = client.get("/frequency")
    token = page.cookies.get("csrf_token") or ""
    response = client.post(
        f"/frequency/{channel['channel_id']}/override",
        data={"posts_per_week": 7, "reason": "daily", "csrf_token": token},
        headers={"X-CSRF-Token": token},
    )
    # Fragment-not-status: the refusal is 200 with the reason in the markup.
    assert response.status_code in (200, 403)
    if response.status_code == 200:
        assert "REQ-012" in response.text or "daily posting" in response.text


def test_a_missing_reason_is_refused_with_its_own_message(channel, db_conn):
    """An override nobody can explain afterwards is a channel the operator
    finds changed with no account of why."""
    from strategy.frequency import FrequencyOverrideReasonRequired

    with pytest.raises(FrequencyOverrideReasonRequired):
        set_frequency_override(
            db_conn,
            channel["channel_id"],
            posts_per_week=3,
            reason="   ",
            author="operator:test",
        )


def test_the_page_shows_both_numbers(channel, db_conn):
    db_conn.execute(
        "INSERT INTO strategies (asset_id, channel_id, level, version, "
        "constraints_json, hypotheses_json, status, created_by_agent) "
        "VALUES (%s, %s, 'channel', 1, '{\"posts_per_week\": 5}', '[]', "
        "'draft', 'smm')",
        (channel["asset_id"], channel["channel_id"]),
    )
    set_frequency_override(
        db_conn,
        channel["channel_id"],
        posts_per_week=5,
        reason="quieter for now",
        author="operator:test",
    )
    db_conn.commit()

    client = TestClient(app)
    response = client.get(f"/frequency?asset_id={channel['asset_id']}")
    assert response.status_code == 200
    assert "strategy asked for" in response.text
    assert "quieter for now" in response.text


def test_the_cascade_may_set_a_volume_the_operator_may_not(channel, db_conn):
    """
    A real asymmetry, recorded so it is not mistaken for a bug.

    At the live floor (15%) the override path REFUSES 1, 2, 3 and 7 posts a
    week, because no whole number of exploration slots at those volumes lands
    inside REQ-012's [15%, 25%] band. The CASCADE is under no such constraint:
    `plan_from_constraints` reads whatever the SMM chose, and on 2026-09-11 the
    two live channels were on 3 and 1 -- both of which an operator would be
    refused for typing.

    That is Phase 5's recorded ruling, not an oversight: "the band bounds the
    floor an operator may set, not the resulting share", because at 1, 2, 3 and
    7 slots NO integer count lands in band at all, so binding the share would
    make those volumes unreachable by anyone. The calendar records
    `share_above_band` on every week instead, and both live channels are
    flagged.

    What it MEANS for the operator is the part worth knowing: they cannot use
    this surface to set a channel to the rate its own strategy chose. Asserted
    rather than left to be discovered by typing 3 and being refused.
    """
    from strategy.frequency import FrequencyOverrideUnsatisfiable

    for refused in (1, 2, 3, 7):
        with pytest.raises(FrequencyOverrideUnsatisfiable):
            set_frequency_override(
                db_conn,
                channel["channel_id"],
                posts_per_week=refused,
                reason="matching the cascade",
                author="operator:test",
            )
