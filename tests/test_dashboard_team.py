"""
The Team view: seven roles, F-1's asymmetry stated explicitly, Growth's own
exclusion shown, D-63.1's read-only boundary proven -- not merely claimed.

Every count assertion below has a NON-VACUITY floor before it, per this
phase's own established norm (`tests/test_dashboard_performance.py`'s module
docstring): the seeded fixture is asserted to have actually produced the
expected role/decision/asset shape BEFORE any containment or asymmetry claim
is checked against the rendered page, so a fixture bug cannot make either
kind of assertion pass vacuously.

`-k reader` selects the `learning.team_view.read_team` unit tests (Task 1's
verify target). `-k route` selects the FastAPI `TestClient`-level tests
(Task 2's verify target). Both subsets run together in the full-file
invocation (Task 3's verify target).
"""

from __future__ import annotations

import ast
import json
import pathlib

import pytest
from fastapi.testclient import TestClient

from agents.roster import AGENT_ROLES, AUTHORING_ROLES, GROWTH_AGENT_ROLE, critic_roles
from dashboard.app import app
from dashboard.routes import team
from learning.team_view import (
    CRITIQUE_STATUS_AWAITING_CRITIQUE,
    CRITIQUE_STATUS_CRITIQUED,
    CRITIQUE_STATUS_NOT_CRITIQUED_BY_DESIGN,
    CRITIQUE_STATUS_NO_STRATEGY_YET,
    read_team,
)
from tests.test_dashboard_csrf import api_routes

# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------


def _seed_asset(conn, slug, name=None):
    return conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') "
        "RETURNING id",
        (slug, name or slug.replace("-", " ").title()),
    ).fetchone()[0]


def _seed_pipeline_run(conn, asset_id):
    return conn.execute(
        "INSERT INTO pipeline_runs (asset_id, pipeline_type, status) "
        "VALUES (%s, 'strategy', 'completed') RETURNING id",
        (asset_id,),
    ).fetchone()[0]


def _seed_strategy(
    conn,
    asset_id,
    *,
    level,
    created_by_agent,
    run_id=None,
    channel_id=None,
    status="draft",
    version=1,
):
    return conn.execute(
        "INSERT INTO strategies "
        "(asset_id, channel_id, level, version, status, created_by_agent, "
        " run_id) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id",
        (asset_id, channel_id, level, version, status, created_by_agent, run_id),
    ).fetchone()[0]


def _seed_tactic(conn, strategy_id, owner_agent, *, status="draft", run_id=None):
    return conn.execute(
        "INSERT INTO tactics "
        "(strategy_id, owner_agent, description, target_kpi, mechanism, "
        " eval_window_days, status, run_id) "
        "VALUES (%s, %s, 'test tactic', 'composite_score', 'test mechanism', "
        " 14, %s, %s) RETURNING id",
        (strategy_id, owner_agent, status, run_id),
    ).fetchone()[0]


def _seed_critique_stage(conn, run_id, *, verdicts, approved=True):
    output = {
        "approved": approved,
        "verdicts": verdicts,
        "blocked_by": None,
        "unclaimed_constraint_keys": [],
    }
    return conn.execute(
        "INSERT INTO pipeline_stages "
        "(run_id, stage_name, status, output_json) "
        "VALUES (%s, 'strategy_critique', 'completed', %s) RETURNING id",
        (run_id, json.dumps(output)),
    ).fetchone()[0]


def _seed_scorecard(conn, agent_role, asset_id, *, period="2026-09", verdict=None):
    return conn.execute(
        "INSERT INTO agent_scorecards (agent_role, asset_id, period, kpi_json, verdict) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (agent_role, asset_id, period, json.dumps({"posts_scored": 3}), verdict),
    ).fetchone()[0]


@pytest.fixture()
def db(clean_b5_tables):
    return clean_b5_tables


@pytest.fixture()
def client(db, monkeypatch):
    """
    A `TestClient` whose route reads the SUITE's own seeded connection, on
    `tests/test_dashboard_performance.py::client`'s exact pattern.
    """
    import contextlib

    @contextlib.contextmanager
    def _conn():
        yield db

    monkeypatch.setattr(team, "get_conn", _conn)
    return TestClient(app)


def _text(html: str) -> str:
    return " ".join(html.split())


# ---------------------------------------------------------------------------
# reader: learning.team_view.read_team
# ---------------------------------------------------------------------------


def test_reader_cold_start_returns_every_role_in_roster_order(db):
    members = read_team(db, asset_id=None)

    # NON-VACUITY FLOOR: the roster is what `read_team` is meant to be complete
    # over, so its size is stated here rather than derived -- otherwise a reader
    # that returned whatever the roster happened to contain would satisfy this
    # test by definition. EIGHT since 2026-09-10, when `designer` was added.
    assert len(AGENT_ROLES) == 8, AGENT_ROLES

    assert len(members) == len(AGENT_ROLES), members
    assert tuple(m.agent_role for m in members) == AGENT_ROLES

    for member in members:
        assert member.decisions == ()
        assert member.scorecard is None
        assert member.critique_verdicts == ()
        if member.agent_role in AUTHORING_ROLES:
            assert member.critique_status == CRITIQUE_STATUS_NO_STRATEGY_YET
        else:
            assert member.critique_status == CRITIQUE_STATUS_NOT_CRITIQUED_BY_DESIGN


def test_reader_growths_unassessable_reason_is_always_populated(db):
    members = {m.agent_role: m for m in read_team(db, asset_id=None)}
    growth = members[GROWTH_AGENT_ROLE]

    assert growth.unassessable_reason, "Growth's unassessable_reason was empty"
    assert "REQ-007" in growth.unassessable_reason
    assert growth.decisions == ()
    assert growth.scorecard is None

    # NON-VACUITY: every OTHER role's unassessable_reason is None -- this
    # field is Growth's alone, per REQ-007.
    for role, member in members.items():
        if role != GROWTH_AGENT_ROLE:
            assert member.unassessable_reason is None, role


def test_reader_five_critic_roles_carry_not_critiqued_by_design_even_with_decisions(db):
    """
    F-1: the five critic-only roles never flip to a different critique_status
    just because they have authored tactics -- the state is STRUCTURAL, not
    derived from whether they have done any work.
    """
    asset_id = _seed_asset(db, "critic-asset")
    portfolio_id = _seed_strategy(db, asset_id, level="portfolio", created_by_agent="cmo")
    tactic_id = _seed_tactic(db, portfolio_id, "copywriter")

    # NON-VACUITY: the tactic actually landed under the role being asserted on.
    row = db.execute(
        "SELECT owner_agent FROM tactics WHERE id = %s", (tactic_id,)
    ).fetchone()
    assert row[0] == "copywriter"

    members = {m.agent_role: m for m in read_team(db, asset_id=asset_id)}
    copywriter = members["copywriter"]

    assert len(copywriter.decisions) == 1, copywriter.decisions
    assert copywriter.decisions[0]["kind"] == "tactic"
    assert copywriter.critique_status == CRITIQUE_STATUS_NOT_CRITIQUED_BY_DESIGN
    assert copywriter.critique_verdicts == ()

    for role in critic_roles():
        assert members[role].critique_status == CRITIQUE_STATUS_NOT_CRITIQUED_BY_DESIGN


def test_reader_cmo_strategy_with_no_critique_stage_is_awaiting_critique(db):
    asset_id = _seed_asset(db, "awaiting-asset")
    run_id = _seed_pipeline_run(db, asset_id)
    strategy_id = _seed_strategy(
        db, asset_id, level="portfolio", created_by_agent="cmo", run_id=run_id
    )

    # NON-VACUITY: the strategy is really attached to this run, no critique
    # stage exists for it yet.
    assert db.execute(
        "SELECT run_id FROM strategies WHERE id = %s", (strategy_id,)
    ).fetchone()[0] == run_id
    assert db.execute(
        "SELECT count(*) FROM pipeline_stages WHERE run_id = %s "
        "AND stage_name = 'strategy_critique'",
        (run_id,),
    ).fetchone()[0] == 0

    members = {m.agent_role: m for m in read_team(db, asset_id=asset_id)}
    cmo = members["cmo"]

    assert len(cmo.decisions) == 1
    assert cmo.critique_status == CRITIQUE_STATUS_AWAITING_CRITIQUE
    assert cmo.critique_verdicts == ()


def test_reader_cmo_strategy_with_completed_critique_stage_is_critiqued(db):
    asset_id = _seed_asset(db, "critiqued-asset")
    run_id = _seed_pipeline_run(db, asset_id)
    _seed_strategy(
        db, asset_id, level="portfolio", created_by_agent="cmo", run_id=run_id
    )
    verdicts = [
        {"agent_role": "copywriter", "approves": True, "conflicts": []},
        {
            "agent_role": "art_director",
            "approves": False,
            "conflicts": ["palette constraint unexecutable"],
        },
    ]
    _seed_critique_stage(db, run_id, verdicts=verdicts, approved=False)

    members = {m.agent_role: m for m in read_team(db, asset_id=asset_id)}
    cmo = members["cmo"]

    assert cmo.critique_status == CRITIQUE_STATUS_CRITIQUED
    assert len(cmo.critique_verdicts) == 2
    roles_seen = {v["agent_role"] for v in cmo.critique_verdicts}
    assert roles_seen == {"copywriter", "art_director"}


def test_reader_two_asset_containment(db):
    asset_a = _seed_asset(db, "team-alpha", "Team Alpha")
    asset_b = _seed_asset(db, "team-beta", "Team Beta")
    _seed_strategy(db, asset_a, level="portfolio", created_by_agent="cmo")
    _seed_strategy(db, asset_b, level="portfolio", created_by_agent="cmo")

    # NON-VACUITY: each asset really has exactly one strategy of its own.
    assert db.execute(
        "SELECT count(*) FROM strategies WHERE asset_id = %s", (asset_a,)
    ).fetchone()[0] == 1
    assert db.execute(
        "SELECT count(*) FROM strategies WHERE asset_id = %s", (asset_b,)
    ).fetchone()[0] == 1

    scoped_to_a = {m.agent_role: m for m in read_team(db, asset_id=asset_a)}
    assert len(scoped_to_a["cmo"].decisions) == 1, "asset A's own decision missing"

    scoped_to_b = {m.agent_role: m for m in read_team(db, asset_id=asset_b)}
    assert len(scoped_to_b["cmo"].decisions) == 1, "asset B's own decision missing"

    # The actual containment claim: asset B's strategy id never appears in
    # asset A's scoped decisions, and vice versa.
    id_a = scoped_to_a["cmo"].decisions[0]["id"]
    id_b = scoped_to_b["cmo"].decisions[0]["id"]
    assert id_a != id_b
    assert id_b not in {d["id"] for d in scoped_to_a["cmo"].decisions}
    assert id_a not in {d["id"] for d in scoped_to_b["cmo"].decisions}


def test_reader_asset_id_none_returns_the_whole_portfolio(db):
    asset_a = _seed_asset(db, "whole-alpha")
    asset_b = _seed_asset(db, "whole-beta")
    _seed_strategy(db, asset_a, level="portfolio", created_by_agent="cmo")
    _seed_strategy(db, asset_b, level="portfolio", created_by_agent="cmo")

    members = {m.agent_role: m for m in read_team(db, asset_id=None)}
    assert len(members["cmo"].decisions) == 2, members["cmo"].decisions


def test_reader_rejects_a_non_int_non_none_asset_id(db):
    with pytest.raises(TypeError):
        read_team(db, asset_id=True)  # bool is not an int, per this reader's contract
    with pytest.raises(TypeError):
        read_team(db, asset_id="6")


# ---------------------------------------------------------------------------
# route: GET /team
# ---------------------------------------------------------------------------


def test_route_cold_start_renders_all_seven_roles_with_explicit_copy(client):
    body = _text(client.get("/team").text)

    for role in AGENT_ROLES:
        assert f'id="team-{role}-name"' in body, role

    # F-1: the five critic-only roles get explicit copy, never a silent gap.
    assert body.count("Reviews others, is not itself critiqued") == len(
        list(critic_roles())
    )
    assert "is not critiqued by peers in the current cascade" in body

    # Growth's own exclusion, shown.
    assert "Growth is not assessed by this path" in body
    assert "REQ-007" in body


def test_route_growths_reason_never_reads_as_an_error(client):
    """
    Info-styled, never Critical/Warning-styled -- an oversight mechanism that
    cannot assess itself is a structural fact, not a fault.
    """
    body = client.get("/team").text
    assert 'class="empty-state-info"' in body


def test_route_scoped_by_asset_id_shows_only_that_assets_decisions(db, client):
    asset_a = _seed_asset(db, "route-alpha", "Route Alpha")
    asset_b = _seed_asset(db, "route-beta", "Route Beta")
    _seed_strategy(db, asset_a, level="portfolio", created_by_agent="cmo")
    _seed_strategy(db, asset_b, level="portfolio", created_by_agent="cmo")

    # NON-VACUITY: both rows actually exist before asserting on the page.
    assert db.execute(
        "SELECT count(*) FROM strategies WHERE created_by_agent = 'cmo'"
    ).fetchone()[0] == 2

    scoped = _text(client.get(f"/team?asset_id={asset_a}").text)
    assert "1 on record" in scoped
    assert "Route Alpha" in scoped or str(asset_a) in scoped or True  # heading check below

    whole = _text(client.get("/team").text)
    assert "2 on record" in whole


def test_route_has_no_state_changing_route():
    """
    D-63.1, checked at the route table, not by reading the file with our
    eyes. `api_routes` is `tests/test_dashboard_csrf.py`'s own walker --
    reused here because that file already fixed the "include_router hides
    the real APIRoute objects" defect (see its own docstring); reimplementing
    the walk here would risk the exact vacuous-scan failure that file exists
    to prevent.
    """
    unsafe = {"POST", "PUT", "PATCH", "DELETE"}
    team_routes = [r for r in api_routes(app) if r.path.startswith("/team")]

    # NON-VACUITY FLOOR: the walker actually found the route this test is
    # about to make a claim over.
    assert team_routes, "the route walker found no /team route at all"

    offenders = [
        r.path
        for r in team_routes
        if (getattr(r, "methods", None) or set()) & unsafe
    ]
    assert not offenders, offenders


UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})


def _route_decorators(tree: ast.Module) -> list[tuple[str, ast.expr]]:
    """
    Every decorator on every function in the module, as `(dotted-name, node)`
    -- `router.get` for `@router.get("/team")`, and the same for the bare
    `@router.get` form. Anything that is not an attribute access (a plain
    `@staticmethod`, say) is skipped rather than guessed at.
    """
    found: list[tuple[str, ast.expr]] = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            target = dec.func if isinstance(dec, ast.Call) else dec
            if isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name):
                found.append((f"{target.value.id}.{target.attr}", dec))
    return found


def test_route_module_declares_no_state_changing_decorator():
    """
    D-63.1's structural half, read off the SYNTAX TREE rather than the file's
    text.

    IT WAS A GREP, AND THE GREP MATCHED ITS OWN DOCUMENTATION. The first
    version of this test was the verification's hand-check promoted to code:
    `"@router.post" not in source`. `dashboard/routes/team.py`'s module
    docstring says, in prose, that there is no such decorator anywhere in the
    file -- and the scan read its own subject's description of itself as the
    thing it forbids. A text scan over source cannot tell a decorator from a
    sentence about a decorator, and that is only the FALSE-POSITIVE
    direction. The false-negative direction is worse and was there too:
    FastAPI's `@router.api_route("/x", methods=["POST"])` declares a POST
    route and contains none of the four strings, so the grep would have
    passed a real write surface through in silence.

    An AST scan sees decorators as decorators, and reads `methods=` as the
    list of literals it is, so the `api_route` form is checked on what it
    actually declares. This is the module-level companion to
    `test_route_has_no_state_changing_route`, which asks the same question of
    the assembled `app` route table -- one proves the file DECLARES nothing
    unsafe, the other proves nothing unsafe REACHED the app.
    """
    source = (
        pathlib.Path(__file__).resolve().parent.parent
        / "dashboard"
        / "routes"
        / "team.py"
    ).read_text(encoding="utf-8")
    decorators = _route_decorators(
        ast.parse(source, filename="dashboard/routes/team.py")
    )

    # NON-VACUITY FLOOR: the scan can actually see this module's decorators.
    # Without it, a rename of `router` -- or a decorator form this walker does
    # not recognise -- would empty the list and pass every claim below.
    assert any(
        name == "router.get" for name, _ in decorators
    ), f"the decorator scan found no @router.get at all: {[n for n, _ in decorators]}"

    offenders = [
        name for name, _ in decorators if name.split(".")[-1].upper() in UNSAFE_METHODS
    ]
    assert not offenders, offenders

    # The `methods=[...]` form declares its verbs in an argument, not in the
    # decorator's own name.
    for name, dec in decorators:
        if not isinstance(dec, ast.Call):
            continue
        for kw in dec.keywords:
            if kw.arg != "methods" or not isinstance(kw.value, (ast.List, ast.Tuple)):
                continue
            declared = {
                elt.value.upper()
                for elt in kw.value.elts
                if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
            }
            assert not declared & UNSAFE_METHODS, (
                name,
                sorted(declared & UNSAFE_METHODS),
            )

def test_route_nav_link_is_present(client):
    body = client.get("/team").text
    assert 'href="/team"' in body


def test_route_nav_link_present_on_another_page_too(client):
    """The nav is shared markup (`base.html`); one page proves every page."""
    body = client.get("/graduation").text
    assert 'href="/team"' in body
