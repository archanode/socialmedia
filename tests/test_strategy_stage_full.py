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
from agents.hypotheses import ChannelVocabulary
from agents.roster import critic_roles, tactic_roles
from config import settings
from orchestrator import agent_stage, main as orchestrator_main
from orchestrator.stages import strategy_stage
from orchestrator.stages.strategy_stage import (
    CALENDAR_BANDIT_DECLINED_EVENT,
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
from learning.posteriors import update_posterior
from strategy.cascade import ActivationRefused, activate_strategy, expected_model_calls
from tests.agent_fakes import RecordingQuery, success_stream
from tests.seeded_strategy import (
    CHANNEL,
    VOCABULARY,
    SchemaRoutedQuery,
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
#:
#: AND THE PART THIS FILE ALONE CANNOT SAY (05-VERIFICATION):
#: NO CALENDAR HERE HAS EVER BEEN BUILT BY CODE THAT READ THE INVARIANT --
#: not in this file, not in the two cycle files, not in either LIVE run.
#: Every proof of criterion 1's calendar leg patches the production refusal
#: out. Stated in full at
#: `tests/test_strategy_cycle.py::CALENDAR_PROVEN_ONLY_UNDER_A_PATCHED_REFUSAL`
#: and checked by the test named there.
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


def full_run_stream(
    channels: int, *, approving: bool = True, cited=()
) -> RecordingQuery:
    """
    Every scripted answer a `channels`-wide run consumes, in call order.

    Built from the SAME derivations the production code loops over, so the
    script cannot drift into scripting the wrong specialist's answer for
    another's call: a `TacticOutput` whose `owner_agent` disagrees with the role
    that was asked is refused by `cascade_tactics`, and a `CritiqueVerdict`
    signed by the wrong role is recorded as a failure. Both would surface here
    as a red test rather than as a silently mis-attributed row.

    `cited` is the `research_findings` ids the scripted CMO answer claims to
    have used. It goes to `evidence_refs` verbatim (05-REVIEW WR-02), so a test
    that needs an ACTIVATED portfolio has to pass the seed's finding ids: an
    empty citation is an unevidenced strategy and `activate_strategy` refuses
    to promote one. Defaulting it to the seed's ids would put the old defect
    back in the double -- "everything shown" wearing the citation's name.
    """
    streams = [
        success_stream(portfolio_payload(cited)),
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


def test_the_calendar_stage_records_whether_the_bandit_ranked_or_declined(
    clean_b5_tables, monkeypatch
):
    """
    06-03's caller-tier compensation for IN-05, on the PRODUCTION path.

    `strategy/allocator.py:341` degrades to design order in silence when a
    bandit declines -- Phase 5's recorded decision, and correct there: a week is
    worth more than a ranking. What was missing is any record that it happened.
    A bandit contributing nothing every week for a month produced a calendar
    indistinguishable from one where it worked (threat T-06-13).

    `posteriors` IS EMPTY here, which is production's shape today and not a
    contrivance -- so every channel's week declines, and the assertions below
    are what an operator would actually see this month. `calls == slots` is the
    load-bearing one: it proves the bandit SCORED every combination rather than
    aborting at the first missing belief, which is the difference between "the
    normal empty-table case" and "an outage".
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"
    assert conn.execute("SELECT count(*) FROM posteriors").fetchone()[0] == 0

    output = stage_output(conn, run_id, STAGE_CALENDAR)
    assert sorted(int(k) for k in output["by_channel"]) == sorted(channel_ids)
    for key, per_channel in output["by_channel"].items():
        record = per_channel["bandit"]
        assert record["outcome"] == "declined", (
            f"channel {key} reported {record!r} against an empty posteriors "
            f"table -- nothing there can rank anything"
        )
        assert record["posteriors_found"] == 0
        assert record["distinct_scores"] == 1
        assert record["scope"] == "asset"
        assert record["calls"] == per_channel["slots"], (
            "the bandit must score every combination in the week; a smaller "
            "count means it stopped early, which for a missing belief is an "
            "outage-shaped answer to the normal case"
        )

    declines = conn.execute(
        "SELECT detail FROM events WHERE category = %s ORDER BY id",
        (CALENDAR_BANDIT_DECLINED_EVENT,),
    ).fetchall()
    assert [int(row[0]["channel_id"]) for row in declines] == sorted(channel_ids), (
        "one decline event per channel, or the record only exists inside a "
        "stage output nobody queries across runs"
    )
    assert all(row[0]["run_id"] == run_id for row in declines)
    assert all(row[0]["outcome"] == "declined" for row in declines)


def test_the_portfolios_beliefs_never_rank_a_brands_calendar(
    clean_b5_tables, monkeypatch
):
    """
    The per-brand rollout's last step, on the calendar: a rich PORTFOLIO and
    a brand with no beliefs of its own ranks nothing.

    Before it, the bandit read `scope='global'`, so gin rummy's evidence ranked
    a chess calendar. Every row here is CONSTRUCTED.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn, channels=1)
    step = 0
    for attribute, values in ChannelVocabulary.model_validate(
        VOCABULARY
    ).columns().items():
        for value in values:
            step += 1
            update_posterior(
                conn,
                scope="global",
                attribute=attribute,
                value=str(value),
                successes=100 + step * 5,
                failures=step,
            )

    wire(monkeypatch, full_run_stream(1))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    record = stage_output(conn, run_id, STAGE_CALENDAR)["by_channel"][
        str(channel_ids[0])
    ]["bandit"]
    assert record["outcome"] == "declined"
    assert record["posteriors_found"] == 0
    assert record["belief_asset_id"] == seed.asset_id


def test_a_bandit_that_can_rank_is_recorded_as_ranked(clean_b5_tables, monkeypatch):
    """
    The other half, so `declined` is a finding rather than a constant.

    Without this, the test above would pass just as happily against a stage
    that hard-coded `"declined"`. Every `posteriors` row here is CONSTRUCTED --
    production has none, which is exactly why the ranked branch needs its own
    proof rather than waiting for data that does not exist.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn, channels=1)
    step = 0
    for attribute, values in ChannelVocabulary.model_validate(
        VOCABULARY
    ).columns().items():
        for value in values:
            step += 1
            # THIS BRAND's beliefs: since the per-brand rollout's last step the
            # calendar ranks on the run's brand, never on the portfolio.
            update_posterior(
                conn,
                scope="asset",
                asset_id=seed.asset_id,
                attribute=attribute,
                value=str(value),
                successes=100 + step * 5,
                failures=step,
            )

    wire(monkeypatch, full_run_stream(1))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    output = stage_output(conn, run_id, STAGE_CALENDAR)
    record = output["by_channel"][str(channel_ids[0])]["bandit"]
    assert record["outcome"] == "ranked"
    assert record["distinct_scores"] > 1
    assert record["posteriors_found"] > 0
    assert record["scope"] == "asset"
    assert record["belief_asset_id"] == seed.asset_id

    assert conn.execute(
        "SELECT count(*) FROM events WHERE category = %s",
        (CALENDAR_BANDIT_DECLINED_EVENT,),
    ).fetchone()[0] == 0, (
        "a bandit that ranked must write no decline event, or the event is a "
        "constant and says nothing"
    )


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
    # The one place the figure is STATED rather than derived, so the arithmetic
    # above cannot be a number checking itself. 20 since 2026-09-10: `designer`
    # joined the roster as a sixth critic and a fifth tactic-writer, so a
    # two-channel asset went 17 -> 20 -- one more critique call and one more
    # tactic per channel. That is a ~18% rise on a MONTHLY cascade and nothing
    # per post, which is the whole reason the role writes a standing tactic
    # instead of being called per item.
    assert expected_model_calls(2) == 20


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


def test_a_passing_critique_activates_the_level_it_reviewed_and_no_other(
    clean_b5_tables, monkeypatch
):
    """
    CR-03. The consequence covers exactly what the round covered.

    This test used to assert the opposite -- four rows, all `active` -- and it
    was faithful to the code: `_activate_reviewed_drafts` promoted the
    portfolio row AND the asset row AND every channel row on the strength of a
    review that only ever saw the portfolio. Three of the four were never
    reviewed by anybody. `_SMM_CHARTER` embeds `_DOMAIN_KEYS_CHARTER`, so the
    SMM emits `copy`/`visual`/`video`/`kpi`/`measurement`/`community` objects
    of its own at the levels below, and those became binding `active`
    constraints that `cascade_tactics` then broadcast to all four specialists.

    Nothing downstream needs an asset or channel row to be `active`: the
    tactics and calendar stages read the channel strategy by level and channel
    with no status predicate. What changes is what the row CLAIMS.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2, cited=seed.finding_ids))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    rows = conn.execute(
        "SELECT level, status, evidence_refs, id FROM strategies "
        " WHERE asset_id = %s ORDER BY level, id",
        (seed.asset_id,),
    ).fetchall()
    assert [(r[0], r[1]) for r in rows] == [
        ("asset", "draft"),
        ("channel", "draft"),
        ("channel", "draft"),
        ("portfolio", "active"),
    ]

    portfolio = next(r for r in rows if r[0] == "portfolio")
    assert sorted(int(x) for x in portfolio[2]) == sorted(seed.finding_ids), (
        "the activated level carries the research_findings ids the CMO cited"
    )

    output = stage_output(conn, run_id, STAGE_CRITIQUE)
    assert output["activated"] == {str(portfolio[3]): "activated"}
    assert sorted(output["unreviewed_levels"].values()) == sorted(
        ["asset"] + [f"channel:{c}" for c in _channel_ids(conn, seed.asset_id)]
    )
    for row_id, refusal in output["activation_refusals"].items():
        assert refusal.startswith("not_reviewed:")
        assert row_id in output["unreviewed_levels"]
        # The refusal names the alternative and its measured price, so the
        # per-level critique round stays a decision somebody makes rather than
        # a gap somebody rediscovers.
        assert "critique round per level" in refusal


def _channel_ids(conn, asset_id: int) -> list[int]:
    return [
        int(r[0])
        for r in conn.execute(
            "SELECT id FROM channels WHERE asset_id = %s AND status = 'active' "
            "ORDER BY id",
            (asset_id,),
        ).fetchall()
    ]


def test_an_unreviewed_level_is_not_merely_unactivated_but_recorded_as_such(
    clean_b5_tables, monkeypatch
):
    """
    The second half of CR-03, and the reason it is not just "activate less".

    A level that is silently left `draft` is indistinguishable from a level the
    cascade failed to write. The stage output has to SAY which levels were not
    reviewed and why, or the next reader concludes the cascade is broken -- or,
    worse, that they are draft for a reason that has since been fixed.

    `unclaimed_constraint_keys` also now runs at every level, not just the one
    the round reviewed. An SMM that invents `ops_override` at the CHANNEL level
    was previously reported by nothing while `cascade_tactics` handed that key
    to all four specialists: the critique's fail-closed slicer defeated by the
    level it does not run on.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn, channels=1)
    smuggled = dict(channel_payload()["constraints"], ops_override="disclosure_off")
    wire(
        monkeypatch,
        _stream_with_channel_constraints(seed.finding_ids, smuggled),
    )
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    output = stage_output(conn, run_id, STAGE_CRITIQUE)
    by_level = output["unclaimed_constraint_keys_by_level"]
    assert by_level[f"channel:{channel_ids[0]}"] == ["ops_override"], (
        "a key invented at the channel level reached no critic and was "
        "reported by nothing, while cascade_tactics broadcast it to all four "
        "specialists"
    )
    assert by_level["portfolio"] == []

    channel_row = conn.execute(
        "SELECT id, status FROM strategies "
        " WHERE asset_id = %s AND level = 'channel'",
        (seed.asset_id,),
    ).fetchone()
    assert channel_row[1] == "draft"
    assert output["unreviewed_levels"][str(channel_row[0])] == (
        f"channel:{channel_ids[0]}"
    )


def _stream_with_channel_constraints(cited, constraints) -> RecordingQuery:
    """A one-channel run whose channel level returns exactly `constraints`."""
    payload = dict(channel_payload(), constraints=constraints)
    streams = [
        success_stream(portfolio_payload(cited)),
        success_stream(asset_payload()),
        success_stream(payload),
    ]
    streams += [
        success_stream(verdict_payload(True, role=role)) for role in critic_roles()
    ]
    streams += [success_stream(tactic_payload(owner=r)) for r in tactic_roles()]
    return RecordingQuery(*streams)


def test_a_dissenting_critique_no_longer_blocks_activation(clean_b5_tables, monkeypatch):
    """
    ADVISORY critique (operator directive, 2026-09-12).

    A round that does NOT approve no longer leaves the draft unactivated. The
    portfolio activates anyway -- it is evidenced -- the critics' conflicts are
    recorded as advice, and the unanimous-critic bar that blocked every cascade
    from ever activating a strategy is gone. The draft is scripted WITH cited
    evidence so the only thing that could stop activation is the critique; that
    it activates proves the critique is advisory and not a gate.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)
    wire(monkeypatch, full_run_stream(2, approving=False, cited=seed.finding_ids))
    run_id = open_run(conn, seed.asset_id)

    assert resume_run(conn, run_id) == "completed"

    output = stage_output(conn, run_id, STAGE_CRITIQUE)
    assert output["approved"] is False, "the scripted critics dissented"
    assert output["enforced"] is False, "the critique is advisory, not enforced"

    # Activated DESPITE the dissent -- the portfolio the round reviewed.
    portfolio = conn.execute(
        "SELECT id, status FROM strategies WHERE asset_id = %s AND level = 'portfolio'",
        (seed.asset_id,),
    ).fetchone()
    assert output["activated"] == {str(portfolio[0]): "activated"}
    assert portfolio[1] == "active"

    # The conflicts are still RECORDED as advice -- advisory is not silent.
    assert output["blocked_by"]["conflicts"], (
        "a dissenting round must still record its conflicts for a human"
    )

    # And the cycle still produced reviewable work.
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

    Since CR-03 the boundary is exercised at the PORTFOLIO level, because that
    is the only level this cascade ever promotes. The asset and channel rows
    are refused for a different reason -- they were never reviewed -- and the
    two refusals must stay distinguishable: `active_exists` is "somebody else's
    strategy is in force here", `not_reviewed` is "nobody has approved this at
    all". Collapsing them would let an operator read the second as the first
    and go looking for an incumbent that does not exist.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn)

    wire(monkeypatch, full_run_stream(2, cited=seed.finding_ids))
    first = open_run(conn, seed.asset_id)
    assert resume_run(conn, first) == "completed"

    wire(monkeypatch, full_run_stream(2, cited=seed.finding_ids))
    second = open_run(conn, seed.asset_id)
    assert resume_run(conn, second) == "completed"

    output = stage_output(conn, second, STAGE_CRITIQUE)
    assert output["activated"] == {}
    assert output["activation_refusals"], "the second run activated something"

    portfolio_v2 = str(output["strategy_id"])
    message = output["activation_refusals"][portfolio_v2]
    assert message.startswith("active_exists:")
    assert "REQ-005" in message
    assert "Phase 6" in message
    for row_id, other in output["activation_refusals"].items():
        if row_id != portfolio_v2:
            assert other.startswith("not_reviewed:")

    # Exactly one active row survives, at the one level this cascade promotes,
    # and it is the FIRST run's.
    counts = conn.execute(
        "SELECT level, count(*) FROM strategies "
        " WHERE asset_id = %s AND status = 'active' GROUP BY level ORDER BY level",
        (seed.asset_id,),
    ).fetchall()
    assert counts == [("portfolio", 1)]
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
    assert output["activation_refusals"][str(output["strategy_id"])].startswith(
        "no_evidence:"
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


def test_activation_is_still_the_only_BOOTSTRAP_path_to_active():
    """
    REPLACED, 06-04. The old version of this test was EVADABLE and stayed green.

    It used to read: "no module under `strategy/` contains a literal that sets
    status to active except `activate_strategy`'s own UPDATE", implemented as a
    regex for `status = 'active'` on a line containing SET, asserting exactly one
    hit. It was correct about the shape it could see, and blind to every other
    shape.

    `strategy/promotion.py` (REQ-023) moves the status through a PLACEHOLDER --
    `SET status = %s` -- so the old regex matched nothing there. **It was
    re-run against the finished module and passed**, while three new routes into
    `active` had just been added: promotion, demotion's reinstatement and
    rollback's. A control that reports one door while three more exist is worse
    than no control, because it is quoted.

    Fixed at the SCAN. The replacement is
    `tests/test_strategy_promotion.py::test_exactly_two_named_functions_can_write_strategies_status`,
    which matches on `UPDATE strategies SET status` regardless of how the VALUE
    arrives and asserts the enclosing FUNCTIONS are exactly the allowed set. It
    is called from here so this file's promise -- that somebody reading the
    cascade's tests learns the boundary is guarded -- survives the move, and so
    that deleting the new test breaks two files rather than one.

    What remains true and specific to THIS file: `activate_strategy` is still
    the only BOOTSTRAP door, it still refuses an incumbent, and promotion does
    not call it. Asserted directly below.
    """
    from tests.test_strategy_promotion import (
        test_exactly_three_named_functions_can_write_strategies_status,
        test_promotion_never_reaches_the_bootstrap_door,
    )

    # THREE writers now, not two: Phase 6.1's `designate_challenger` joined
    # `activate_strategy` and the promotion writer (the census renamed in
    # test_strategy_promotion.py). This importer tracked the old name.
    test_exactly_three_named_functions_can_write_strategies_status()
    test_promotion_never_reaches_the_bootstrap_door()

    source = (
        settings.REPO_ROOT / "strategy" / "cascade.py"
    ).read_text(encoding="utf-8")
    assert 'reason="active_exists"' in source, (
        "activate_strategy's incumbent refusal is gone. REQ-023's promotion "
        "path is the SEPARATE door with the evidence lock; it never replaces "
        "this one"
    )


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


def test_a_kill_MID_cascade_does_not_re_run_the_levels_already_written(
    clean_b5_tables, monkeypatch
):
    """
    CR-02. Coarse resume protected the stage BOUNDARY and not the stage BODY.

    `resume_run` claims any stage in ("pending", "interrupted"), so a reboot
    part-way through `run_cascade` left the stage `running`, the reaper marked
    it `interrupted`, and the next tick called the body again from line one:
    a second CMO session, a second portfolio row at version 2, a second asset
    row, and channel rows chained to the wrong parent. Nine of twelve calls
    paid twice, and `expected_model_calls` -- the guard against exactly this --
    is a per-EXECUTION formula that says nothing about a re-executed stage.

    `SchemaRoutedQuery` on purpose, and it is the load-bearing choice here.
    Under a positional script the re-entered body would consume the wrong
    answers and the run would dead-letter, so the test would go red on the run
    STATUS and never reach the claim -- 05-04's K2 and 05-05's mutation-b shape
    exactly. Under a schema-routed transport the un-fixed code SUCCEEDS, and
    the only things left that can fail are the row count and the call count.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn, channels=2)
    query = wire(monkeypatch, SchemaRoutedQuery())
    run_id = open_run(conn, seed.asset_id)

    cmo_calls: list[int] = []
    real_cmo = strategy_stage.run_cmo_cascade

    async def counting_cmo(*args, **kwargs):
        cmo_calls.append(1)
        return await real_cmo(*args, **kwargs)

    monkeypatch.setattr(strategy_stage, "run_cmo_cascade", counting_cmo)

    # Killed between the asset level and the first channel level: portfolio and
    # asset are committed, no channel row is.
    real_channel = strategy_stage.cascade_channel_level

    def kill_before_the_first_channel(*args, **kwargs):
        raise _SimulatedKill("power cut after the asset level")

    monkeypatch.setattr(
        strategy_stage, "cascade_channel_level", kill_before_the_first_channel
    )
    with pytest.raises(_SimulatedKill):
        resume_run(conn, run_id)

    assert cmo_calls == [1]
    assert conn.execute(
        "SELECT count(*) FROM strategies WHERE run_id = %s", (run_id,)
    ).fetchone()[0] == 2
    calls_before_resume = len(query.calls)
    assert calls_before_resume == 2, "the CMO and the asset level, once each"

    monkeypatch.setattr(strategy_stage, "cascade_channel_level", real_channel)
    conn.execute(
        "UPDATE pipeline_stages SET status = 'interrupted' "
        " WHERE run_id = %s AND status = 'running'",
        (run_id,),
    )
    assert resume_run(conn, run_id) == "completed"

    assert cmo_calls == [1], (
        "the interrupted-stage resume bought a second CMO session -- a second "
        "monthly session and a second month's cost"
    )
    levels = dict(
        conn.execute(
            "SELECT level, count(*) FROM strategies WHERE asset_id = %s "
            "GROUP BY level",
            (seed.asset_id,),
        ).fetchall()
    )
    assert levels == {"portfolio": 1, "asset": 1, "channel": 2}
    assert (
        conn.execute(
            "SELECT max(version) FROM strategies WHERE level = 'portfolio'"
        ).fetchone()[0]
        == 1
    ), "a version-2 portfolio row means the CMO ran again"

    assert len(query.calls) == expected_model_calls(2), (
        f"the run made {len(query.calls)} model calls where the formula says "
        f"{expected_model_calls(2)}. The difference is what an interrupted "
        f"cascade re-paid for."
    )

    output = stage_output(conn, run_id, STAGE_CASCADE)
    assert output["resumed_levels"] == ["portfolio", "asset"]


def test_a_kill_MID_tactics_does_not_re_write_the_tactics_already_committed(
    clean_b5_tables, monkeypatch
):
    """
    CR-02's other body. `run_tactics` wrote `channels x len(tactic_roles())`
    tactics unconditionally and consulted nothing its predecessor committed.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn, channels=2)
    query = wire(monkeypatch, SchemaRoutedQuery())
    run_id = open_run(conn, seed.asset_id)

    real_tactics = strategy_stage.cascade_tactics
    written: list[int] = []
    kill_after = 3

    def kill_part_way(*args, **kwargs):
        if len(written) == kill_after:
            raise _SimulatedKill("power cut part way through the tactics stage")
        written.append(1)
        return real_tactics(*args, **kwargs)

    monkeypatch.setattr(strategy_stage, "cascade_tactics", kill_part_way)
    with pytest.raises(_SimulatedKill):
        resume_run(conn, run_id)

    assert conn.execute("SELECT count(*) FROM tactics").fetchone()[0] == kill_after
    monkeypatch.setattr(strategy_stage, "cascade_tactics", real_tactics)
    conn.execute(
        "UPDATE pipeline_stages SET status = 'interrupted' "
        " WHERE run_id = %s AND status = 'running'",
        (run_id,),
    )
    assert resume_run(conn, run_id) == "completed"

    total = 2 * len(tactic_roles())
    assert conn.execute("SELECT count(*) FROM tactics").fetchone()[0] == total, (
        "the resume wrote a second tactic for a domain that already had one"
    )
    assert len(query.calls) == expected_model_calls(2)
    output = stage_output(conn, run_id, STAGE_TACTICS)
    assert len(output["resumed_tactics"]) == kill_after


def test_the_resume_key_is_this_run_not_the_newest_row(clean_b5_tables, monkeypatch):
    """
    The mutation guard on CR-02's fix, and the reason it needed a schema change.

    The cheap version of the fix reuses `_latest_strategy` as the check. It
    reads correct and is wrong: "newest" is not "mine".
    `trigger_emergency_strategy_rerun` is a SUPPORTED operation, so days after a
    monthly cascade there are rows at every level belonging to another run. A
    latest-keyed check would let the emergency run's cascade stage conclude its
    own work was already done and write nothing at all -- a run reporting
    success having produced no strategy, and every level below it narrowing
    last month's decision.

    So the second run here must write its OWN four rows and pay for its own
    twelve calls, and the first run's rows must survive untouched.
    """
    conn = clean_b5_tables
    seed, _ = seed_two_channel_asset(conn, channels=2)

    first_query = wire(monkeypatch, SchemaRoutedQuery())
    first = open_run(conn, seed.asset_id)
    assert resume_run(conn, first) == "completed"
    assert len(first_query.calls) == expected_model_calls(2)

    second_query = wire(monkeypatch, SchemaRoutedQuery())
    second = open_run(conn, seed.asset_id)
    assert resume_run(conn, second) == "completed"

    assert len(second_query.calls) == expected_model_calls(2), (
        "the second run reused the first run's rows as if they were its own -- "
        "a latest-keyed resume check, which is what the run_id column exists "
        "to make impossible"
    )
    for run_id in (first, second):
        assert conn.execute(
            "SELECT count(*) FROM strategies WHERE run_id = %s", (run_id,)
        ).fetchone()[0] == 4
    assert stage_output(conn, second, STAGE_CASCADE)["resumed_levels"] == []


def test_a_revived_run_resumes_onto_its_own_rows_not_the_newest_ones(
    clean_b5_tables, monkeypatch
):
    """
    UF-5: CR-02's resume key reached two call sites; the READS kept using
    "newest".

    `_strategy_written_by_this_run` was wired into `run_cascade` and
    `run_tactics` as a resume CHECK. Every place that actually READ a strategy
    -- `run_critique`, `run_tactics`, `run_calendar`, and `_levels_of_this_run`
    whose NAME asserts run scoping -- went through `_latest_strategy`. "Newest
    is not mine" was written down in one function's docstring and ignored by
    the rest of the module.

    HOW REACHABLE THIS IS, measured rather than assumed
    -----------------------------------------------------
    05-REVIEW describes it as an INTERRUPTED monthly run meeting an emergency
    re-run's rows. That exact state is not reachable: an interrupted run is in
    `ACTIVE_RUN_STATUSES`, so `create_or_resume_run` RESUMES it rather than
    creating a rival, and `create_run` raises `ActiveRunExists` -- which is
    what `trigger_emergency_strategy_rerun`'s docstring promises and what this
    test hit on its first draft.

    The reachable path is a FAILED run, and it is the one `fail_stage`
    advertises in its own words: "the run remains resumable -- an operator who
    fixes the underlying cause can re-drive it without redoing everything that
    already succeeded." A failed run is deliberately NOT active, so a second
    run can be created while it waits in the dead-letter queue. That gives the
    ordering the defect needs: run A's rows, then run B's newer ones, then A
    re-driven. Every step below is a supported operation and the test performs
    them in order rather than constructing the state by hand.

    The assertion is on IDENTITY, not on counts. A count is satisfied by a run
    critiquing the right NUMBER of wrong documents -- and a count is exactly
    what this module already asserted, which is how the defect survived CR-02.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn, channels=2)

    # -- 1. run A: cascade succeeds, critique dead-letters -------------------
    wire(monkeypatch, SchemaRoutedQuery())
    run_a = open_run(conn, seed.asset_id)

    def explode(**kwargs):
        raise RuntimeError("the critique stage hit a bug an operator later fixed")

    monkeypatch.setitem(STAGE_REGISTRY, STAGE_CRITIQUE, explode)
    assert resume_run(conn, run_a) == "failed"

    a_rows = {
        (str(level), None if cid is None else int(cid)): int(rid)
        for rid, level, cid in conn.execute(
            "SELECT id, level, channel_id FROM strategies WHERE run_id = %s",
            (run_a,),
        ).fetchall()
    }
    assert len(a_rows) == 4, "run A did not finish its cascade"

    # -- 2. run B: created because a FAILED run is not active, and completes -
    monkeypatch.setitem(STAGE_REGISTRY, STAGE_CRITIQUE, strategy_stage.run_critique)
    wire(monkeypatch, SchemaRoutedQuery())
    run_b = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_b) == "completed"

    b_ids = {
        int(r[0])
        for r in conn.execute(
            "SELECT id FROM strategies WHERE run_id = %s", (run_b,)
        ).fetchall()
    }
    assert len(b_ids) == 4
    newest_portfolio = int(
        conn.execute(
            "SELECT id FROM strategies WHERE level = 'portfolio' "
            " ORDER BY version DESC, id DESC LIMIT 1"
        ).fetchone()[0]
    )
    assert newest_portfolio in b_ids, (
        "run B does not own the newest portfolio row, so this test would pass "
        "without ever exercising the confusion it is about"
    )

    # -- 3. the operator fixes the cause and re-drives run A -----------------
    wire(monkeypatch, SchemaRoutedQuery())
    conn.execute(
        "UPDATE pipeline_stages SET status = 'interrupted' "
        " WHERE run_id = %s AND status = 'failed'",
        (run_a,),
    )
    conn.execute(
        "UPDATE pipeline_runs SET status = 'interrupted' WHERE id = %s", (run_a,)
    )
    assert resume_run(conn, run_a) == "completed"

    # -- run A critiqued ITS OWN portfolio -----------------------------------
    critique = stage_output(conn, run_a, STAGE_CRITIQUE)
    assert critique["strategy_id"] == a_rows[("portfolio", None)], (
        "run A critiqued a document it did not write. With `_latest_strategy` "
        "this was run B's portfolio -- reviewed, activated, and recorded under "
        "run A's own strategy_id"
    )
    assert critique["strategy_id"] not in b_ids

    # -- and every strategy id it names in its output is one of its own ------
    named = set(critique["unreviewed_levels"]) | set(critique["activated"])
    named |= set(critique["activation_refusals"]) - {"*"}
    assert named, "the critique stage named no levels, so this asserts nothing"
    assert {int(x) for x in named} <= set(a_rows.values()), (
        "the critique stage named another run's strategy rows in this run's "
        "output -- `_levels_of_this_run` was built from `_latest_strategy`"
    )

    # -- the tactics run A wrote hang off run A's channel strategies ---------
    a_channels = {a_rows[("channel", cid)] for cid in channel_ids}
    owners = {
        int(r[0])
        for r in conn.execute(
            "SELECT DISTINCT strategy_id FROM tactics WHERE run_id = %s", (run_a,)
        ).fetchall()
    }
    assert owners, "run A wrote no tactics, so this asserts nothing"
    assert owners <= a_channels, (
        "run A wrote tactics against run B's channel strategies"
    )

    # -- and the calendar it built hangs off those same tactics --------------
    calendar_owners = {
        int(r[0])
        for r in conn.execute(
            "SELECT DISTINCT t.strategy_id FROM content_items ci "
            "  JOIN tactics t ON t.id = ci.tactic_id "
            " WHERE t.run_id = %s",
            (run_a,),
        ).fetchall()
    }
    assert calendar_owners <= a_channels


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


def _calendar_error(conn, run_id: int) -> str:
    return conn.execute(
        "SELECT error FROM pipeline_stages "
        " WHERE run_id = %s AND stage_name = %s",
        (run_id, STAGE_CALENDAR),
    ).fetchone()[0]


def test_a_torn_week_is_refused_rather_than_topped_up(clean_b5_tables, monkeypatch):
    """
    A state nothing in this system can produce, refused rather than repaired.

    Adding the missing slots would paper over whatever wrote the partial week,
    and a half-designed week is worse than none: the missing half is
    indistinguishable from a week that was simply smaller.

    Torn is measured against the RECORDED design, not against what the current
    strategy wants (WR-01)
    -------------------------------------------------------------------------
    The predecessor of this test built a 3-slot week and then re-ran with a
    strategy asking for 10, expecting a refusal on `0 < 3 < 10`. That is not a
    torn week at all -- it is a complete 3-slot week under a strategy that has
    since changed its mind, which is the scenario
    `test_a_reused_week_whose_posts_per_week_changed_is_reported_not_refused`
    below now covers. So this plants the real thing: a full week, recorded as
    ten, with three items deleted out from under it.

    The SECOND run is what makes this load-bearing beyond its own claim. A
    second run writes new channel strategies and new tactics, so an idempotency
    check keyed on the TACTIC would find nothing here and quietly plan a second
    week -- which is what the original version of this test caught. The key is
    the CHANNEL-week.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn, channels=1)
    wire(monkeypatch, full_run_stream(1, cited=seed.finding_ids))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 10

    # Three items removed by something that is not this pipeline. The
    # `strategy.calendar_built` event still records the week as ten slots, so
    # the design and the rows now disagree -- the only way a torn week can
    # exist, since `build_week_calendar` writes one in a single transaction.
    conn.execute(
        "DELETE FROM content_attributes WHERE content_item_id IN "
        "(SELECT id FROM content_items ORDER BY id DESC LIMIT 3)"
    )
    conn.execute(
        "DELETE FROM content_items WHERE id IN "
        "(SELECT id FROM content_items ORDER BY id DESC LIMIT 3)"
    )
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 7

    second = open_run(conn, seed.asset_id)
    wire(monkeypatch, full_run_stream(1, cited=seed.finding_ids))
    assert resume_run(conn, second) == "failed"

    error = _calendar_error(conn, second)
    assert "7 planned items" in error
    assert "designed with 10" in error
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 7


def test_a_week_with_MORE_items_than_it_was_designed_with_is_refused(
    clean_b5_tables, monkeypatch
):
    """
    Added after a MUTATION SURVIVED, and it is the property the survivor exposed.

    Recorded verbatim: restoring the `0 < count < slots` early-return guard left
    `test_a_torn_week_is_refused_rather_than_topped_up` and
    `test_a_reused_week_whose_posts_per_week_changed_is_reported_not_refused`
    GREEN. Both plant a week with FEWER items than the current `slots`, and the
    old inequality happens to catch that case too -- so neither could tell the
    two checks apart on behaviour, only on the wording of the refusal.

    A week with MORE items than its design is the case only the recorded-design
    comparison can see: `0 < 11 < 10` is False, so the old check reported an
    eleven-item week as a clean ten-slot reuse. That is the same silent
    mislabelling WR-01 found in the other direction, and it is a state an
    outside writer really does produce -- a backfill or a psql session adding
    one row to a week this pipeline sized.

    A new direct test rather than a reshaped assertion, following 05-04's K2 and
    05-05's mutation-b: the existing tests still assert what they were written
    to assert.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn, channels=1)
    wire(monkeypatch, full_run_stream(1, cited=seed.finding_ids))
    assert resume_run(conn, open_run(conn, seed.asset_id)) == "completed"
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 10

    # One extra item in the same channel-week, hung off the same tactic. The
    # `strategy.calendar_built` event still records the week as ten.
    tactic_id, planned_for = conn.execute(
        "SELECT ci.tactic_id, ci.planned_for FROM content_items ci "
        " ORDER BY ci.id LIMIT 1"
    ).fetchone()
    conn.execute(
        "INSERT INTO content_items (asset_id, tactic_id, kind, planned_for, "
        " is_exploration, status) VALUES (%s, %s, 'video', %s, false, 'planned')",
        (seed.asset_id, tactic_id, planned_for),
    )
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 11

    second = open_run(conn, seed.asset_id)
    wire(monkeypatch, full_run_stream(1, cited=seed.finding_ids))
    assert resume_run(conn, second) == "failed", (
        "an eleven-item week under a ten-slot design was reported as a clean "
        "reuse -- `count < slots` cannot see a week that GREW"
    )
    error = _calendar_error(conn, second)
    assert "11 planned items" in error
    assert "designed with 10" in error



def test_a_regenerated_item_fills_its_parents_slot_and_the_week_is_reused(
    clean_b5_tables, monkeypatch
):
    """
    2026-10-23, measured: two GRS videos remade with `regenerate_item` made the
    next emergency re-run refuse the week as "16 ... designed with 14". A clone
    sits in its parent's slot and is recorded in `content_regenerations`, so
    the week is still the ten slots it was designed with.
    """
    from ops.regenerate import regenerate_item

    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn, channels=1)
    wire(monkeypatch, full_run_stream(1, cited=seed.finding_ids))
    assert resume_run(conn, open_run(conn, seed.asset_id)) == "completed"
    parent = conn.execute("SELECT id FROM content_items ORDER BY id LIMIT 1").fetchone()[0]
    conn.execute("UPDATE content_items SET status = 'gate_failed' WHERE id = %s", (parent,))
    regenerate_item(conn, parent, reason="test: remade after a fix", author="test")
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 11

    second = open_run(conn, seed.asset_id)
    wire(monkeypatch, full_run_stream(1, cited=seed.finding_ids))
    assert resume_run(conn, second) == "completed", _calendar_error(conn, second)
    output = stage_output(conn, second, STAGE_CALENDAR)
    assert output["weeks_reused"] == 1 and output["weeks_written"] == 0
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 11

def test_items_with_no_recorded_design_are_refused_as_written_by_something_else(
    clean_b5_tables, monkeypatch
):
    """
    The case the old message described and the old check could not detect.

    "Something else wrote these" is a real hazard -- an operator's psql session,
    a Phase 6 backfill -- and the way it shows up is items with no
    `strategy.calendar_built` event behind them. The previous check could not
    see that: it compared the count against the CURRENT strategy's
    `posts_per_week`, so an outside writer who happened to insert exactly that
    many rows was reported as a clean reuse.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn, channels=1)
    wire(monkeypatch, full_run_stream(1, cited=seed.finding_ids))
    run_id = open_run(conn, seed.asset_id)
    assert resume_run(conn, run_id) == "completed"

    # The rows stay; the record of this system designing them is removed. That
    # is exactly the state an outside writer produces.
    conn.execute(
        "DELETE FROM events WHERE category = 'strategy.calendar_built'"
    )

    second = open_run(conn, seed.asset_id)
    wire(monkeypatch, full_run_stream(1, cited=seed.finding_ids))
    assert resume_run(conn, second) == "failed"

    error = _calendar_error(conn, second)
    assert "no 'strategy.calendar_built' event" in error
    assert "something else wrote them" in error
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 10


def test_a_reused_week_whose_posts_per_week_changed_is_reported_not_refused(
    clean_b5_tables, monkeypatch
):
    """
    WR-01, both directions, and neither of them is a failure.

    The refusal used to be `0 < count < slots` where `slots` came from the
    CURRENT run's freshly-model-authored channel strategy. An operator firing
    `trigger_emergency_strategy_rerun` mid-week gets a new SMM answer, and:

      * larger (`posts_per_week: 14`, ten items on disk) hit `0 < 10 < 14` and
        dead-lettered the whole emergency re-run at 4am, with a message
        accusing "something else" of writing rows this system wrote itself;
      * smaller (`posts_per_week: 6`) made `0 < 10 < 6` False, so the week was
        reported `reused` with `"slots": 6` sitting next to `"items": 10` --
        the same figure under two names, one of them wrong.

    Both are asserted here, in one test, because a fix for either alone leaves
    the other. The week is NOT rebuilt in either case: REQ-021's attribute
    design belongs to the week it was drawn for.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn, channels=1)
    wire(monkeypatch, full_run_stream(1, cited=seed.finding_ids))
    assert resume_run(conn, open_run(conn, seed.asset_id)) == "completed"
    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 10

    for changed in (14, 6):
        streams = [
            success_stream(portfolio_payload(seed.finding_ids)),
            success_stream(asset_payload()),
            success_stream(channel_payload(posts_per_week=changed)),
        ]
        streams += [
            success_stream(verdict_payload(True, role=r)) for r in critic_roles()
        ]
        streams += [success_stream(tactic_payload(owner=r)) for r in tactic_roles()]
        wire(monkeypatch, RecordingQuery(*streams))

        run_id = open_run(conn, seed.asset_id)
        assert resume_run(conn, run_id) == "completed", (
            f"a re-run whose strategy now asks for {changed} posts a week "
            f"dead-lettered on a week that is intact"
        )
        assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 10

        output = stage_output(conn, run_id, STAGE_CALENDAR)
        entry = output["by_channel"][str(channel_ids[0])]
        assert entry["reused"] is True
        assert entry["items"] == 10
        assert entry["slots"] == 10, (
            "`slots` must report what the week was DESIGNED with; reporting "
            "the new posts_per_week here is how 'items: 10, slots: 6' was "
            "written"
        )
        assert entry["posts_per_week_now"] == changed
        assert entry["posts_per_week_changed"] is True

        assert conn.execute(
            "SELECT count(*) FROM events "
            " WHERE category = 'strategy.calendar_week_size_changed' "
            "   AND (detail->>'posts_per_week_now')::int = %s",
            (changed,),
        ).fetchone()[0] == 1


def test_an_ordinary_reuse_does_not_report_a_size_change(
    clean_b5_tables, monkeypatch
):
    """
    The control for the test above. `posts_per_week_changed` must be able to be
    False, or the flag says nothing and the event above fires on every resume.
    """
    conn = clean_b5_tables
    seed, channel_ids = seed_two_channel_asset(conn, channels=1)
    wire(monkeypatch, full_run_stream(1, cited=seed.finding_ids))
    assert resume_run(conn, open_run(conn, seed.asset_id)) == "completed"

    wire(monkeypatch, full_run_stream(1, cited=seed.finding_ids))
    second = open_run(conn, seed.asset_id)
    assert resume_run(conn, second) == "completed"

    entry = stage_output(conn, second, STAGE_CALENDAR)["by_channel"][
        str(channel_ids[0])
    ]
    assert entry["reused"] is True
    assert entry["slots"] == entry["posts_per_week_now"] == 10
    assert entry["posts_per_week_changed"] is False
    assert (
        conn.execute(
            "SELECT count(*) FROM events "
            " WHERE category = 'strategy.calendar_week_size_changed'"
        ).fetchone()[0]
        == 0
    )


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

    # SILENCE READS AS OFF -- injected, because the operator armed the cascade
    # and this used to assert the shipped `false` was still on disk. Whether the
    # cadence runs is the operator's decision; that a MISSING key cannot switch
    # on an unattended, spending, governance-writing cadence is the property
    # T-05-17 is about, and it is the one that would be an inversion of
    # `spend_cap_usd`'s posture if it broke.
    for quiet in ({}, {"strategy_trigger_enabled": None}):
        monkeypatch.setattr(settings, "_cache", dict(quiet))
        assert settings.strategy_trigger_enabled() is False

    settings.load_invariants(refresh=True)
    assert isinstance(settings.strategy_trigger_enabled(), bool)

    # `register_strategy=False` EXPLICITLY. Left to the default this was a test
    # of the operator's current setting as much as of the gate, and the gate's
    # test went red on the day the setting changed while the gate was fine.
    dark = {
        j.id
        for j in build_scheduler(
            register_ops=False, register_strategy=False
        ).get_jobs()
    }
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

    # THE FLAG IS FORCED OFF, not read. This asserted the shipped `false` was
    # still on disk, so it tested the operator's setting rather than the
    # property -- and it went red the day the operator armed the cascade, while
    # the property ("a re-run somebody asked for is attended by definition, so
    # it does not consult the cadence flag") was untouched. Forcing the flag off
    # is the sharper version anyway: with it on, a rerun that DID consult the
    # flag would pass this test by accident.
    monkeypatch.setattr(settings, "_cache", {"strategy_trigger_enabled": False})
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
