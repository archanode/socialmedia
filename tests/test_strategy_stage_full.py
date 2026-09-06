"""
The full-breadth cascade: two channels, every domain, resume-safe, dark.

What each group is for, in one sentence
-----------------------------------------
* BREADTH: one portfolio row, ONE asset row, one channel row per channel, and a
  tactic per domain per channel -- with the `parent_version_id` chain walked
  recursively, because an orphaned chain reads as a complete tree to anything
  that walks it and terminates at the row that IS there.
* CALL COUNT: the observed count from a recording fake, asserted against
  `expected_model_calls` -- a FORMULA over the roster, not a restated number.
  This is the regression guard on CLAUDE.md's "cost scales with post volume x
  15", so a second critique round or a retry loop is a red test rather than a
  surprise on a bill.
* ACTIVATION: REQ-005's boundary. A draft activates where nothing is active;
  replacing something active is refused by name and the draft stays draft.
* RESUME: killed after the cascade, the re-driven run does NOT re-invoke the
  CMO and writes no duplicate rows; killed mid-calendar, the channel that
  already has its week keeps exactly one.
* DARK: false and absent both register no job; true registers the monthly
  trigger; the emergency entry point works without the flag.

Every model answer here is SCRIPTED. These prove the cascade's mechanics and
its cost SHAPE; they prove nothing about what a live cascade costs, which is
`strategy/cascade.py`'s measured table and 05-05's live cycle.
"""

from __future__ import annotations

import datetime as dt
import functools

import pytest

from agents import roster as roster_module
from agents.roster import critic_roles, tactic_roles
from config import settings
from orchestrator import agent_stage, main as orchestrator_main
from orchestrator.stages import strategy_stage
from orchestrator.stages.strategy_stage import (
    CALENDAR_TACTIC_ROLE,
    PIPELINE_TYPE,
    STAGE_CALENDAR,
    STAGE_CASCADE,
    STAGE_CRITIQUE,
    STAGE_NAMES,
    STAGE_TACTICS,
    StrategyStageInputMissing,
    active_channels,
)
from orchestrator.state_machine import (
    PIPELINES,
    STAGE_REGISTRY,
    create_run,
    load_stages,
    resume_run,
)
from strategy.cascade import ActivationRefused, activate_strategy, expected_model_calls
from tests.agent_fakes import RecordingQuery, success_stream
from tests.seeded_strategy import (
    CHANNEL,
    asset_payload,
    channel_payload,
    portfolio_payload,
    seed_strategy_inputs,
    tactic_payload,
    verdict_payload,
)

#: Supplied EXPLICITLY by every test here, and said out loud for the same
#: reason `tests/test_strategy_cascade.py` says it: `exploration_floor` is null
#: in `config/invariants.yaml`, so the production path refuses. No calendar in
#: this file has ever been built from the invariant.
TEST_EXPLORATION_FLOOR = 0.20

SECOND_CHANNEL = {
    "platform": "instagram",
    "handle": "@seeded_strategy_asset_ig",
    "follower_tier": "nano",
    "autonomy_level": "gated",
    "status": "active",
}


class _SimulatedKill(BaseException):
    """
    A BaseException, deliberately -- `tests/test_research_stage.py`'s type.

    `resume_run` catches `Exception` and turns it into a failed stage with a
    dead letter, which is a DIFFERENT outcome from a kill. A BaseException
    propagates straight out and leaves the stage committed as 'running' with no
    completion and no error: the wreckage `taskkill /F` leaves.
    """


# ---------------------------------------------------------------------------
# Seeding and doubles
# ---------------------------------------------------------------------------


def seed_two_channel_asset(conn, *, channels: int = 2):
    """The seeded asset, widened to `channels` active channels."""
    seed = seed_strategy_inputs(conn)
    ids = [seed.channel_id]
    for index in range(1, channels):
        spec = dict(SECOND_CHANNEL)
        spec["handle"] = f"{SECOND_CHANNEL['handle']}{index}"
        ids.append(
            int(
                conn.execute(
                    "INSERT INTO channels "
                    "(asset_id, platform, handle, follower_tier, autonomy_level, "
                    " status) VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
                    (
                        seed.asset_id,
                        spec["platform"],
                        spec["handle"],
                        spec["follower_tier"],
                        spec["autonomy_level"],
                        spec["status"],
                    ),
                ).fetchone()[0]
            )
        )
    return seed, ids


def full_run_stream(channels: int, *, approving: bool = True) -> RecordingQuery:
    """
    Every scripted answer a `channels`-wide run consumes, in call order.

    Built from the SAME derivations the production code loops over, so the
    script cannot drift into scripting the wrong specialist's answer for
    another's call: a `TacticOutput` whose `owner_agent` disagrees with the role
    that was asked is refused by `cascade_tactics`, and a `CritiqueVerdict`
    signed by the wrong role is recorded as a failure. Both would surface here
    as a red test rather than as a silently mis-attributed row.
    """
    streams = [
        success_stream(portfolio_payload()),
        success_stream(asset_payload()),
    ]
    streams += [success_stream(channel_payload()) for _ in range(channels)]
    streams += [
        success_stream(verdict_payload(approving, role=role))
        for role in critic_roles()
    ]
    for _ in range(channels):
        streams += [success_stream(tactic_payload(owner=r)) for r in tactic_roles()]
    return RecordingQuery(*streams)


class SchemaRoutedQuery:
    """
    A transport double that answers by WHAT WAS ASKED, not by call position.

    `full_run_stream` scripts answers positionally, which is right for asserting
    a call ORDER and wrong for one specific question: whether a resumed run
    re-executes a completed stage. A positional script runs out of the right
    answers the moment a stage repeats, so the run dead-letters -- and the test
    then goes red on the run's STATUS rather than on the count it exists to
    check. That is a test noticing a mutation without naming it.

    This routes on the JSON-schema title in the options and, for the two
    per-role schemas, on which charter the options carry. A repeated stage
    therefore gets correct answers and SUCCEEDS, leaving the invocation count as
    the only thing that can notice.
    """

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, *, prompt, options=None, **kwargs):
        self.calls.append({"prompt": prompt, "options": options})
        schema = (getattr(options, "output_format", None) or {}).get("schema", {})
        title = schema.get("title")
        charter = getattr(options, "system_prompt", "") or ""

        if title == "StrategyOutput":
            payload = (
                channel_payload()
                if "vocabulary" in prompt
                else (asset_payload() if "one brand asset" in prompt else portfolio_payload())
            )
        elif title == "CritiqueVerdict":
            role = next(r for r in critic_roles() if f"the string {r}." in charter)
            payload = verdict_payload(role=role)
        elif title == "TacticOutput":
            role = next(r for r in tactic_roles() if f"string {r}" in charter)
            payload = tactic_payload(owner=role)
        else:  # pragma: no cover - a new schema must be taught to this double
            raise AssertionError(f"unrouted schema {title!r}")

        stream = success_stream(payload)

        async def _iter():
            for message in stream:
                yield message

        return _iter()


def wire(monkeypatch, query) -> object:
    """Point both production model seams at the script and supply the floor."""
    monkeypatch.setattr(agent_stage, "_default_query_fn", lambda: query)
    monkeypatch.setattr(
        strategy_stage, "resolve_exploration_floor", lambda: TEST_EXPLORATION_FLOOR
    )
    return query


def open_run(conn, asset_id: int) -> int:
    return create_run(conn, asset_id, PIPELINE_TYPE, STAGE_NAMES)


def stage_output(conn, run_id: int, stage_name: str) -> dict:
    row = conn.execute(
        "SELECT output_json FROM pipeline_stages "
        " WHERE run_id = %s AND stage_name = %s ORDER BY id LIMIT 1",
        (run_id, stage_name),
    ).fetchone()
    return row[0] or {}


def lineage(conn, strategy_id: int) -> list[str]:
    """
    Levels from this row up to the root, via the recursive CTE the schema
    comments describe. Walking rather than joining is the point: an orphaned
    child terminates the walk cleanly and looks like a complete tree.
    """
    rows = conn.execute(
        "WITH RECURSIVE chain AS ("
        "  SELECT id, level, parent_version_id, 0 AS depth FROM strategies "
        "   WHERE id = %s "
        "  UNION ALL "
        "  SELECT s.id, s.level, s.parent_version_id, chain.depth + 1 "
        "    FROM strategies s JOIN chain ON s.id = chain.parent_version_id"
        ") SELECT level FROM chain ORDER BY depth",
        (strategy_id,),
    ).fetchall()
    return [r[0] for r in rows]


# ---------------------------------------------------------------------------
# 1. Breadth
# ---------------------------------------------------------------------------


def test_a_two_channel_run_writes_one_portfolio_one_asset_and_two_channel_rows(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2))
    run_id = open_run(conn, seed.asset_id)

    assert resume_run(conn, run_id) == "completed"

    levels = conn.execute(
        "SELECT level, count(*) FROM strategies WHERE asset_id = %s "
        "GROUP BY level ORDER BY level",
        (seed.asset_id,),
    ).fetchall()
    assert levels == [("asset", 1), ("channel", 2), ("portfolio", 1)], (
        "the asset level must run ONCE however many channels there are; two "
        "asset rows would mean each channel narrowed a different parent"
    )
    written = {
        int(r[0])
        for r in conn.execute(
            "SELECT channel_id FROM strategies WHERE level = 'channel'"
        ).fetchall()
    }
    assert written == set(channel_ids)


def test_every_channel_row_chains_through_the_asset_row_to_the_portfolio(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    channel_rows = conn.execute(
        "SELECT id FROM strategies WHERE level = 'channel' ORDER BY id"
    ).fetchall()
    assert len(channel_rows) == 2
    for (strategy_id,) in channel_rows:
        assert lineage(conn, int(strategy_id)) == ["channel", "asset", "portfolio"]


def test_every_specialist_domain_gets_a_tactic_on_every_channel(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    rows = conn.execute(
        "SELECT s.channel_id, t.owner_agent FROM tactics t "
        "  JOIN strategies s ON s.id = t.strategy_id "
        " ORDER BY s.channel_id, t.owner_agent"
    ).fetchall()
    expected = sorted(
        (channel_id, role) for channel_id in channel_ids for role in tactic_roles()
    )
    assert [(int(c), r) for c, r in rows] == expected
    assert len(rows) == 2 * len(tactic_roles())


def test_growth_writes_no_tactic_because_its_schema_is_a_verdict():
    """
    REQ-007's boundary showing up as a TYPE rather than as a list.

    Derived from the roster's `output_schema`, so a hand-maintained "the four
    that write tactics" cannot drift away from what the roster says.
    """
    assert "growth_analytics" not in tactic_roles()
    assert "growth_analytics" in critic_roles()
    assert set(tactic_roles()) < set(critic_roles())


def test_each_channel_gets_its_own_week_of_content(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    items = conn.execute(
        "SELECT count(*) FROM content_items WHERE asset_id = %s", (seed.asset_id,)
    ).fetchone()[0]
    assert items == 20, "ten planned posts per channel, two channels"

    orphans = conn.execute(
        "SELECT count(*) FROM content_items ci "
        "LEFT JOIN content_attributes ca ON ca.content_item_id = ci.id "
        "WHERE ca.content_item_id IS NULL"
    ).fetchone()[0]
    assert orphans == 0

    output = stage_output(conn, run_id, STAGE_CALENDAR)
    assert output["weeks_written"] == 2
    assert output["weeks_reused"] == 0
    assert sorted(int(k) for k in output["by_channel"]) == sorted(channel_ids)


def test_the_calendar_files_every_item_against_the_copywriter_tactic(
    clean_b5_tables, monkeypatch
):
    """
    `content_items.tactic_id` holds ONE tactic and a channel now has four.

    The choice is copy, because copy is the only domain that applies to every
    slot, and it is asserted rather than left to "whichever ran last" -- which
    is what `ORDER BY id DESC` over all four would have given.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    owners = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT t.owner_agent FROM content_items ci "
            "  JOIN tactics t ON t.id = ci.tactic_id"
        ).fetchall()
    }
    assert owners == {CALENDAR_TACTIC_ROLE}


def test_an_asset_with_no_active_channel_is_refused_rather_than_skipped(
    clean_b5_tables,
):
    conn = clean_b5_tables
    asset_id = conn.execute(
        "INSERT INTO assets (slug, name, vertical, status) "
        "VALUES ('lonely', 'Lonely', 'hobby', 'active') RETURNING id"
    ).fetchone()[0]
    with pytest.raises(StrategyStageInputMissing, match="no active channel"):
        active_channels(conn, int(asset_id))


def test_an_inactive_channel_gets_no_strategy(clean_b5_tables, monkeypatch):
    """
    `status = 'active'` is a real filter, not decoration. A paused channel that
    quietly received a strategy and a week of content would be a channel the
    system plans to post to after somebody turned it off.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn)
    conn.execute(
        "UPDATE channels SET status = 'paused' WHERE id = %s", (channel_ids[1],)
    )
    wire(monkeypatch, full_run_stream(1))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    written = [
        int(r[0])
        for r in conn.execute(
            "SELECT channel_id FROM strategies WHERE level = 'channel'"
        ).fetchall()
    ]
    assert written == [channel_ids[0]]


# ---------------------------------------------------------------------------
# 2. The call count, asserted against a formula
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("channels", [1, 2, 3])
def test_the_observed_call_count_equals_the_formula(
    clean_b5_tables, monkeypatch, channels
):
    """
    THE cost regression guard. A recording fake counts what actually happened;
    `expected_model_calls` computes what should have. Neither is a constant.

    Parametrized over three widths so the SHAPE is asserted, not one point: a
    change that made the critique per-channel would still match at one channel.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn, channels=channels)
    query = wire(monkeypatch, full_run_stream(channels))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    assert len(query.calls) == expected_model_calls(channels)


def test_the_formula_is_arithmetic_over_the_roster_and_the_channel_count():
    """
    Written out independently of the implementation, so the two must agree.

    1 CMO + 1 SMM asset + one SMM channel call per channel + one critique call
    per critic + one tactic call per domain per channel.
    """
    for channels in (1, 2, 5):
        assert expected_model_calls(channels) == (
            1
            + 1
            + channels
            + len(critic_roles())
            + channels * len(tactic_roles())
        )
    assert expected_model_calls(2) == 17


def test_the_formula_moves_when_the_roster_does(monkeypatch):
    """
    Non-vacuity. If removing an agent did not change the number, the assertion
    above would be a number checking itself.
    """
    before = expected_model_calls(2)
    trimmed = tuple(
        spec for spec in roster_module.ROSTER if spec.agent_role != "video_producer"
    )
    monkeypatch.setattr(roster_module, "ROSTER", trimmed)
    # One fewer critic (once per run) and one fewer tactic domain (per channel).
    assert expected_model_calls(2) == before - 1 - 2


def test_the_critique_round_is_per_run_not_per_channel(clean_b5_tables, monkeypatch):
    """
    The critics review the PORTFOLIO draft, which is one document however many
    channels hang off it. Asserted on the ledger rather than inferred from the
    total, so a compensating change elsewhere cannot hide it.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn, channels=3)
    wire(monkeypatch, full_run_stream(3))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    critique_rows = conn.execute(
        "SELECT count(*) FROM cost_ledger WHERE ref_id LIKE 'strategy:%%:critique:%%'"
    ).fetchone()[0]
    assert critique_rows == len(critic_roles())


def test_the_formula_refuses_a_run_with_no_channels():
    with pytest.raises(ValueError, match="at least one channel"):
        expected_model_calls(0)


def test_the_calendar_stage_makes_no_model_call(clean_b5_tables, monkeypatch):
    """
    A governance quota is not something a model helps decide. Asserted by
    counting calls before and after the stage the state machine drives.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)
    query = wire(monkeypatch, full_run_stream(2))
    run_id = open_run(conn, seed.asset_id)

    before: list[int] = []
    original = STAGE_REGISTRY[STAGE_CALENDAR]

    def counting(**kwargs):
        before.append(len(query.calls))
        return original(**kwargs)

    monkeypatch.setitem(STAGE_REGISTRY, STAGE_CALENDAR, counting)
    assert resume_run(conn, run_id) == "completed"
    assert before == [len(query.calls)]


# ---------------------------------------------------------------------------
# 3. Activation: REQ-005's boundary
# ---------------------------------------------------------------------------


def test_a_passing_critique_activates_every_level_with_the_cmos_evidence(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    rows = conn.execute(
        "SELECT level, status, evidence_refs FROM strategies "
        " WHERE asset_id = %s ORDER BY level, id",
        (seed.asset_id,),
    ).fetchall()
    assert [(r[0], r[1]) for r in rows] == [
        ("asset", "active"),
        ("channel", "active"),
        ("channel", "active"),
        ("portfolio", "active"),
    ]
    for _level, _status, refs in rows:
        assert sorted(int(x) for x in refs) == sorted(seed.finding_ids), (
            "every activated level carries the research_findings ids the CMO "
            "actually read -- the asset and channel levels read none of their "
            "own, and what evidences them is the portfolio decision they narrow"
        )


def test_a_blocked_critique_leaves_every_level_draft(clean_b5_tables, monkeypatch):
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2, approving=False))
    run_id = open_run(conn, seed.asset_id)

    assert resume_run(conn, run_id) == "completed", (
        "a blocked critique is a legitimate cycle outcome, not a stage failure"
    )
    statuses = {
        r[0]
        for r in conn.execute(
            "SELECT DISTINCT status FROM strategies WHERE asset_id = %s",
            (seed.asset_id,),
        ).fetchall()
    }
    assert statuses == {"draft"}

    output = stage_output(conn, run_id, STAGE_CRITIQUE)
    assert output["approved"] is False
    assert output["enforced"] is True
    assert output["activated"] == {}
    assert "critique blocked" in output["activation_refusals"]["*"]

    # And the degraded cycle still produced reviewable work.
    assert conn.execute("SELECT count(*) FROM tactics").fetchone()[0] == 2 * len(
        tactic_roles()
    )
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 20


def test_activation_refuses_to_replace_an_active_strategy(
    clean_b5_tables, monkeypatch
):
    """
    THE REQ-005 boundary. Nothing active -> activating is bootstrap, not a
    change. Something active -> replacing it IS a change, and the evidence
    gating for that is Phase 6's, so this refuses and says so.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)

    wire(monkeypatch, full_run_stream(2))
    first = open_run(conn, seed.asset_id)
    assert resume_run(conn, first) == "completed"

    wire(monkeypatch, full_run_stream(2))
    second = open_run(conn, seed.asset_id)
    assert resume_run(conn, second) == "completed"

    output = stage_output(conn, second, STAGE_CRITIQUE)
    assert output["activated"] == {}
    assert output["activation_refusals"], "the second run activated something"
    for message in output["activation_refusals"].values():
        assert message.startswith("active_exists:")
        assert "REQ-005" in message
        assert "Phase 6" in message

    # Exactly one active row per level survives, and it is the FIRST run's.
    counts = conn.execute(
        "SELECT level, count(*) FROM strategies "
        " WHERE asset_id = %s AND status = 'active' GROUP BY level ORDER BY level",
        (seed.asset_id,),
    ).fetchall()
    assert counts == [("asset", 1), ("channel", 2), ("portfolio", 1)]
    assert (
        conn.execute(
            "SELECT count(*) FROM strategies "
            " WHERE asset_id = %s AND status = 'draft' AND version = 2",
            (seed.asset_id,),
        ).fetchone()[0]
        == 4
    ), "the second run's drafts must survive as drafts, reviewable"


def test_activation_with_no_evidence_is_refused_and_the_cycle_still_completes(
    clean_b5_tables, monkeypatch
):
    """
    A degraded cycle produces reviewable drafts and a calendar, not a crash.

    The seed carries no findings, so the CMO reads none and the portfolio row's
    `evidence_refs` is empty. `strategies_active_needs_evidence` would refuse
    the INSERT anyway -- this refuses first, so the operator reads "this cascade
    read no research" instead of a Postgres constraint name inside a dead letter.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn, with_findings=False)
    wire(monkeypatch, full_run_stream(1))
    run_id = open_run(conn, seed.asset_id)

    assert resume_run(conn, run_id) == "completed"
    output = stage_output(conn, run_id, STAGE_CRITIQUE)
    assert output["approved"] is True
    assert output["activated"] == {}
    assert all(
        m.startswith("no_evidence:") for m in output["activation_refusals"].values()
    )
    statuses = {
        r[0]
        for r in conn.execute("SELECT DISTINCT status FROM strategies").fetchall()
    }
    assert statuses == {"draft"}
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 10


def test_activating_an_already_active_row_is_idempotent_not_a_refusal(
    clean_b5_tables,
):
    """
    Resume safety at row granularity. A crash between two levels' activations
    leaves the first active, and the re-driven stage must finish the job rather
    than report that its own earlier work is in the way.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn, with_findings=True)
    from agents.hypotheses import StrategyOutput
    from strategy import insert_strategy

    row = insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=None,
        level="portfolio",
        output=StrategyOutput.model_validate(portfolio_payload()),
        created_by_agent="cmo",
        evidence_refs=list(seed.finding_ids),
    )
    refs = list(seed.finding_ids)
    assert activate_strategy(conn, strategy_id=row.id, evidence_refs=refs) == (
        "activated"
    )
    assert activate_strategy(conn, strategy_id=row.id, evidence_refs=refs) == (
        "already_active"
    )
    assert (
        conn.execute(
            "SELECT count(*) FROM strategies WHERE status = 'active'"
        ).fetchone()[0]
        == 1
    )


def test_activation_refuses_a_row_that_is_not_a_draft(clean_b5_tables):
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn, with_findings=True)
    from agents.hypotheses import StrategyOutput
    from strategy import insert_strategy

    row = insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=None,
        level="portfolio",
        output=StrategyOutput.model_validate(portfolio_payload()),
        created_by_agent="cmo",
        evidence_refs=list(seed.finding_ids),
        status="superseded",
    )
    with pytest.raises(ActivationRefused) as caught:
        activate_strategy(
            conn, strategy_id=row.id, evidence_refs=list(seed.finding_ids)
        )
    assert caught.value.reason == "not_a_draft"


def test_activation_is_the_only_path_to_active_in_the_strategy_package():
    """
    One function, so REQ-005's boundary lives in one place.

    AST would over-reach here (the tracer's INSERT takes a `status` parameter
    that legitimately defaults to 'draft'), so this asserts the narrower, exact
    claim: no module under `strategy/` contains a literal that sets status to
    active except `activate_strategy`'s own UPDATE.
    """
    import pathlib
    import re

    offenders = []
    pattern = re.compile(r"status\s*=\s*'active'", re.IGNORECASE)
    for path in sorted((settings.REPO_ROOT / "strategy").rglob("*.py")):
        for number, line in enumerate(
            path.read_text(encoding="utf-8").splitlines(), start=1
        ):
            if pattern.search(line) and "SET" in line.upper():
                offenders.append(f"{path.name}:{number}")
    assert offenders == ["cascade.py:" + offenders[0].split(":")[1]], offenders
    assert len(offenders) == 1


# ---------------------------------------------------------------------------
# 4. Resume
# ---------------------------------------------------------------------------


def test_a_kill_after_the_cascade_resumes_without_re_invoking_the_cmo(
    clean_b5_tables, monkeypatch
):
    """
    The expensive half must not run twice. Asserted on the INVOCATION COUNT,
    not on row counts: a second CMO call that produced an identical strategy
    would write a version-2 row that a count of distinct levels would miss, and
    it would have cost a second month's money either way.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)
    query = wire(monkeypatch, full_run_stream(2))
    run_id = open_run(conn, seed.asset_id)

    executions: list[str] = []

    def counting(name, body):
        @functools.wraps(body)
        def wrapper(**kwargs):
            executions.append(name)
            return body(**kwargs)

        return wrapper

    for name in STAGE_NAMES:
        monkeypatch.setitem(
            STAGE_REGISTRY, name, counting(name, STAGE_REGISTRY[name])
        )

    def kill(**kwargs):
        executions.append(STAGE_CRITIQUE)
        raise _SimulatedKill("power cut mid-critique")

    monkeypatch.setitem(STAGE_REGISTRY, STAGE_CRITIQUE, kill)
    with pytest.raises(_SimulatedKill):
        resume_run(conn, run_id)

    stages = {s["stage_name"]: s["status"] for s in load_stages(conn, run_id)}
    assert stages[STAGE_CASCADE] == "completed"
    assert stages[STAGE_CRITIQUE] == "running", (
        "a hard kill leaves 'running' wreckage; 'failed' would mean the process "
        "got a chance to clean up and this is not testing a crash"
    )
    calls_after_kill = len(query.calls)
    strategies_after_kill = conn.execute(
        "SELECT count(*) FROM strategies"
    ).fetchone()[0]
    assert strategies_after_kill == 4

    # The reaper's verdict is what makes it claimable again.
    conn.execute(
        "UPDATE pipeline_stages SET status = 'interrupted' "
        " WHERE run_id = %s AND status = 'running'",
        (run_id,),
    )
    monkeypatch.setitem(
        STAGE_REGISTRY,
        STAGE_CRITIQUE,
        counting(STAGE_CRITIQUE, strategy_stage.run_critique),
    )
    assert resume_run(conn, run_id) == "completed"

    assert executions.count(STAGE_CASCADE) == 1, (
        "the resume re-ran the CMO's stage; a second monthly session is a "
        "second month's cost and a second portfolio strategy"
    )
    assert executions.count(STAGE_CRITIQUE) == 2  # once killed, once completed
    assert conn.execute("SELECT count(*) FROM strategies").fetchone()[0] == 4, (
        "the resume duplicated strategy rows"
    )
    # And the calls the resume made are exactly the ones the cascade did NOT.
    assert len(query.calls) == expected_model_calls(2)
    assert calls_after_kill == 1 + 1 + 2


def test_the_resume_does_not_re_invoke_the_cmo_even_when_a_second_call_would_work(
    clean_b5_tables, monkeypatch
):
    """
    The invocation count as the thing that CAN fail, which it could not above.

    Written because mutating `resume_run` to re-execute completed stages turned
    the test above red on `resume_run(...) == "completed"` -- not on its
    invocation-count assertion. The scripted stream ran out, the re-executed CMO
    got a tactic payload, and the run dead-lettered. So the mutation was noticed
    without being NAMED: the count assertion had never been the thing that
    failed, and it would have stayed green if the script had been longer.

    Doubling the positional script does NOT fix that -- the resume restarts at
    call index 4, not 0, so the re-executed CMO still gets a critic's verdict.
    What fixes it is a transport that answers by WHAT WAS ASKED
    (`SchemaRoutedQuery`), under which a repeated stage succeeds and the run
    completes. The only thing left that can notice is the count. Same shape as
    05-03's `_prose_ids` finding: a new direct test for the exposed property,
    not a reshaped assertion.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)

    wire(monkeypatch, SchemaRoutedQuery())
    run_id = open_run(conn, seed.asset_id)

    cmo_calls: list[int] = []
    real_cmo = strategy_stage.run_cmo_cascade

    async def counting_cmo(*args, **kwargs):
        cmo_calls.append(1)
        return await real_cmo(*args, **kwargs)

    monkeypatch.setattr(strategy_stage, "run_cmo_cascade", counting_cmo)

    def kill(**kwargs):
        raise _SimulatedKill("power cut mid-critique")

    original_critique = STAGE_REGISTRY[STAGE_CRITIQUE]
    monkeypatch.setitem(STAGE_REGISTRY, STAGE_CRITIQUE, kill)
    with pytest.raises(_SimulatedKill):
        resume_run(conn, run_id)
    assert len(cmo_calls) == 1

    conn.execute(
        "UPDATE pipeline_stages SET status = 'interrupted' "
        " WHERE run_id = %s AND status = 'running'",
        (run_id,),
    )
    monkeypatch.setitem(STAGE_REGISTRY, STAGE_CRITIQUE, original_critique)
    assert resume_run(conn, run_id) == "completed"

    assert len(cmo_calls) == 1, (
        "the resume invoked the CMO a second time -- a second monthly session, "
        "a second month's cost, and a second portfolio strategy for the month"
    )
    assert conn.execute("SELECT count(*) FROM strategies").fetchone()[0] == 4
    assert (
        conn.execute(
            "SELECT count(*) FROM strategies WHERE level = 'portfolio'"
        ).fetchone()[0]
        == 1
    )


def test_a_kill_mid_calendar_does_not_duplicate_the_week_already_written(
    clean_b5_tables, monkeypatch
):
    """
    The channel-week idempotency. `build_week_calendar` writes a week in ONE
    transaction, so the state a crash can leave is "some channels done, others
    not" -- and re-driving must finish the second without rebuilding the first.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2))
    run_id = open_run(conn, seed.asset_id)

    real_build = strategy_stage.build_week_calendar
    seen: list[int] = []

    def kill_on_second_channel(conn_, **kwargs):
        seen.append(kwargs["channel_id"])
        if len(seen) == 2:
            raise _SimulatedKill("power cut between two channels' weeks")
        return real_build(conn_, **kwargs)

    monkeypatch.setattr(strategy_stage, "build_week_calendar", kill_on_second_channel)
    with pytest.raises(_SimulatedKill):
        resume_run(conn, run_id)

    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 10

    monkeypatch.setattr(strategy_stage, "build_week_calendar", real_build)
    conn.execute(
        "UPDATE pipeline_stages SET status = 'interrupted' "
        " WHERE run_id = %s AND status = 'running'",
        (run_id,),
    )
    assert resume_run(conn, run_id) == "completed"

    per_channel = conn.execute(
        "SELECT s.channel_id, count(*) FROM content_items ci "
        "  JOIN tactics t ON t.id = ci.tactic_id "
        "  JOIN strategies s ON s.id = t.strategy_id "
        " GROUP BY s.channel_id ORDER BY s.channel_id"
    ).fetchall()
    assert [(int(c), n) for c, n in per_channel] == [(cid, 10) for cid in channel_ids]

    output = stage_output(conn, run_id, STAGE_CALENDAR)
    assert output["weeks_reused"] == 1
    assert output["weeks_written"] == 1

    orphans = conn.execute(
        "SELECT count(*) FROM content_items ci "
        "LEFT JOIN content_attributes ca ON ca.content_item_id = ci.id "
        "WHERE ca.content_item_id IS NULL"
    ).fetchone()[0]
    assert orphans == 0


def test_a_second_run_in_the_same_week_does_not_double_the_calendar(
    clean_b5_tables, monkeypatch
):
    """
    The scenario the channel-week key exists for, and it is a REAL operation.

    An emergency re-run days after the monthly cascade writes new channel
    strategies and a new set of tactics. Keyed on the tactic, the calendar would
    see none of the existing items and plan a second week on top of the first --
    twenty posts for a week somebody sized at ten, with nothing in either row
    saying which week they belong to.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn)

    wire(monkeypatch, full_run_stream(2))
    assert resume_run(conn, open_run(conn, seed.asset_id)) == "completed"
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 20

    wire(monkeypatch, full_run_stream(2))
    second = open_run(conn, seed.asset_id)
    assert resume_run(conn, second) == "completed"

    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 20, (
        "the second run planned a second week on top of the first"
    )
    output = stage_output(conn, second, STAGE_CALENDAR)
    assert output["weeks_reused"] == 2
    assert output["weeks_written"] == 0


def test_a_partially_planned_week_is_refused_rather_than_topped_up(
    clean_b5_tables, monkeypatch
):
    """
    A state nothing in this system can produce, refused rather than repaired.

    Adding the missing slots would paper over whatever wrote the partial week,
    and a half-designed week is worse than none: the missing half is
    indistinguishable from a week that was simply smaller.

    The SECOND run is what makes this test load-bearing beyond its own claim.
    A second run writes new channel strategies and new tactics, so an
    idempotency check keyed on the TACTIC would find nothing here and quietly
    plan a second week -- and this test caught exactly that: it was written
    expecting a refusal and got 'completed'. The key is the CHANNEL-week.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn, channels=1)
    wire(monkeypatch, full_run_stream(1))
    run_id = open_run(conn, seed.asset_id)

    real_build = strategy_stage.build_week_calendar

    def half_a_week(conn_, **kwargs):
        return real_build(conn_, **{**kwargs, "slots": 3})

    monkeypatch.setattr(strategy_stage, "build_week_calendar", half_a_week)
    assert resume_run(conn, run_id) == "completed"
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 3

    monkeypatch.setattr(strategy_stage, "build_week_calendar", real_build)
    second = open_run(conn, seed.asset_id)
    wire(monkeypatch, full_run_stream(1))
    assert resume_run(conn, second) == "failed"

    error = conn.execute(
        "SELECT error FROM pipeline_stages "
        " WHERE run_id = %s AND stage_name = %s",
        (second, STAGE_CALENDAR),
    ).fetchone()[0]
    assert "3 of 10" in error
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 3


# ---------------------------------------------------------------------------
# 5. The trigger ships dark
# ---------------------------------------------------------------------------


def test_the_strategy_trigger_is_off_by_default_and_absent_reads_as_off(
    monkeypatch,
):
    """
    T-05-17. Both halves matter and they fail in different directions: `false`
    in the file is the shipped state, and an ABSENT key must read as off too --
    a missing key that switched on an unattended, spending, GOVERNANCE-WRITING
    cadence would be the inversion `spend_cap_usd` refuses to make.
    """
    from orchestrator.scheduler import build_scheduler

    assert (
        settings.load_invariants(refresh=True).get("strategy_trigger_enabled")
        is False
    )
    assert settings.strategy_trigger_enabled() is False

    dark = {j.id for j in build_scheduler(register_ops=False).get_jobs()}
    assert "trigger:strategy" not in dark

    lit = {
        j.id
        for j in build_scheduler(register_ops=False, register_strategy=True).get_jobs()
    }
    assert "trigger:strategy" in lit

    monkeypatch.setattr(settings, "load_invariants", lambda **kw: {})
    assert settings.strategy_trigger_enabled() is False


def test_the_registered_trigger_carries_the_documented_monthly_cadence():
    from orchestrator.scheduler import build_scheduler

    job = next(
        j
        for j in build_scheduler(
            register_ops=False,
            register_tracer=False,
            register_reaper=False,
            register_strategy=True,
        ).get_jobs()
        if j.id == "trigger:strategy"
    )
    fields = {f.name: str(f) for f in job.trigger.fields}
    # Asserted by IDENTITY with the stage module's constants: the cadence lives
    # beside the stage, and two copies of a schedule disagree eventually.
    assert fields["day"] == strategy_stage.STRATEGY_DAY_OF_MONTH
    assert fields["hour"] == str(strategy_stage.STRATEGY_HOUR)
    assert fields["minute"] == str(strategy_stage.STRATEGY_MINUTE)
    assert fields["month"] == "*", "a monthly job must fire in every month"


def test_the_registered_job_body_is_the_real_create_run_path(
    clean_b5_tables, monkeypatch
):
    """
    WIRING, not naming. A job with the right id proves nothing about whether
    the callable behind it opens a real run.
    """
    from orchestrator.scheduler import build_scheduler

    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2))
    monkeypatch.setattr(orchestrator_main, "build_notifier", lambda: None)

    job = next(
        j
        for j in build_scheduler(
            register_ops=False,
            register_tracer=False,
            register_reaper=False,
            register_strategy=True,
        ).get_jobs()
        if j.id == "trigger:strategy"
    )
    statuses = job.func(notifier=None)
    assert statuses, "the tick drove no asset"

    runs = conn.execute(
        "SELECT count(*) FROM pipeline_runs WHERE pipeline_type = 'strategy'"
    ).fetchone()[0]
    assert runs == 1


def test_the_emergency_rerun_needs_no_flag_and_resumes_rather_than_duplicating(
    clean_b5_tables, monkeypatch
):
    """
    Brief §B2's "emergency re-run on a detected step-change", minus the
    detection -- which needs matured outcomes and an evidence threshold, so it
    is Phase 6's. This is the entry point, and it deliberately does not consult
    the cadence flag: a re-run somebody asked for is attended by definition.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2))
    monkeypatch.setattr(orchestrator_main, "build_notifier", lambda: None)

    assert settings.strategy_trigger_enabled() is False
    status = orchestrator_main.trigger_emergency_strategy_rerun(seed.asset_id)
    assert status == "completed"

    assert (
        conn.execute(
            "SELECT count(*) FROM pipeline_runs WHERE pipeline_type = 'strategy'"
        ).fetchone()[0]
        == 1
    )
    assert (
        conn.execute(
            "SELECT count(*) FROM events "
            " WHERE category = 'strategy.emergency_rerun_requested'"
        ).fetchone()[0]
        == 1
    )

    # A second re-run while one is already complete opens a new run rather than
    # resuming a finished one -- and does not double the first run's rows.
    wire(monkeypatch, full_run_stream(2))
    orchestrator_main.trigger_emergency_strategy_rerun(seed.asset_id)
    assert conn.execute("SELECT count(*) FROM strategies").fetchone()[0] == 8


def test_nothing_detects_a_step_change_and_calls_the_rerun_automatically():
    """
    The absence, asserted. `trigger_emergency_strategy_rerun` exists; nothing
    invokes it. Detection is Phase 6's and a caller wired before the detector
    exists would be a re-run fired on a rule nobody wrote.

    AST, not grep, and the first draft of this test proved why: a plain text
    search flagged `orchestrator/scheduler.py`, whose comment explains that the
    emergency path deliberately bypasses the cadence flag. That is the exact
    "flag the prose, delete the explanation" trap `test_permission_discipline`'s
    docstring warns about -- the obvious fix would have been to remove the
    sentence that makes the design legible. A CALL is an `ast.Call` node.
    """
    import ast

    callers = []
    for package in ("orchestrator", "ops", "strategy", "learning", "tools"):
        for path in sorted((settings.REPO_ROOT / package).rglob("*.py")):
            if package == "orchestrator" and path.name == "main.py":
                continue  # where it is DEFINED
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if isinstance(node, ast.Call) and (
                    getattr(node.func, "id", getattr(node.func, "attr", ""))
                    == "trigger_emergency_strategy_rerun"
                ):
                    callers.append(f"{path.relative_to(settings.REPO_ROOT)}:{node.lineno}")
    assert not callers, f"{callers} calls the emergency re-run"


def test_that_caller_scan_would_catch_a_real_call(tmp_path):
    """
    Non-vacuity for the AST narrowing above. Narrowing a check to the point
    where it cannot fire is how a guard becomes decoration.
    """
    import ast

    planted = ast.parse(
        "from orchestrator.main import trigger_emergency_strategy_rerun\n"
        "# a comment naming trigger_emergency_strategy_rerun must NOT count\n"
        "def detector(asset_id):\n"
        "    trigger_emergency_strategy_rerun(asset_id)\n"
    )
    found = [
        node.lineno
        for node in ast.walk(planted)
        if isinstance(node, ast.Call)
        and getattr(node.func, "id", getattr(node.func, "attr", ""))
        == "trigger_emergency_strategy_rerun"
    ]
    assert found == [4]


def test_the_strategy_pipeline_is_still_registered_with_all_four_stages():
    assert PIPELINES[PIPELINE_TYPE] == [
        STAGE_CASCADE,
        STAGE_CRITIQUE,
        STAGE_TACTICS,
        STAGE_CALENDAR,
    ]


def test_no_new_generate_voiceover_call_site_was_introduced():
    """
    RESEARCH Open Question 4, recorded as a test rather than as a sentence.

    T-03-23 was a positional-zip bug against `generation_jobs` rows, fixed in
    Phase 3 by making `model=` mandatory in `_existing_jobs`. CLAUDE.md's note
    is that "Phase 5 wiring it is the event that arms" the trap. This phase
    wires no Video Producer generation call at all: the video specialist writes
    a `tactics` row and nothing else, so the trap is never armed and no new
    regression surface exists to test.

    Asserted as an absence over the two packages this plan touched, so the day
    somebody adds the call site, this test tells them which regression to bring
    with it.
    """
    for package in ("strategy", "community"):
        for path in sorted((settings.REPO_ROOT / package).rglob("*.py")):
            text = path.read_text(encoding="utf-8")
            assert "generate_voiceover" not in text, path
            assert "generation_jobs" not in text, path
