"""
The Phase 5 gate: two cycles kept apart, and every criterion's evidence in one place.

Why there are two cycles and not one
--------------------------------------
05-RESEARCH Open Question 3 asked what "a full cycle ... to a populated calendar"
can mean while Phase 4 cannot produce real research, and answered: prove BOTH,
separately, and never let one be quoted as the other.

  * The SEEDED MECHANISM cycle (this file, non-slow) runs the whole pipeline
    through `create_run`/`resume_run` with scripted model answers over the
    CONSTRUCTED findings in `tests/seeded_strategy.py`. It proves that findings
    become a portfolio strategy, that constraints narrow down the levels, that
    five critics review the draft, that tactics are written per domain and that
    a week of content items with their attributes rows comes out. It proves
    NOTHING about live behaviour: every model answer is a dictionary in a test
    file and every finding was typed by hand.

  * The DEGRADED-LIVE cycle (this file, `-m slow`) runs the same pipeline
    against REAL models over the research Phase 4 can genuinely produce TODAY --
    real `trend_signals` rows staged from the live-captured Creative Center
    envelopes through the production parser, folded into ONE real
    `research_findings` digest row whose competitor, pattern and own-performance
    sections are EMPTY and say so. It proves the cascade survives real models on
    sparse real input. It is not a healthy cycle and this file never calls it
    one.

A HEALTHY-live cycle -- one whose research sections are populated because the
research actually ran -- is not proven anywhere, by anything, and cannot be
until an operator sets `competitor_median_min_n`, buys a residential proxy and
the REQ-017 canary becomes reachable (04-VERIFICATION). `CRITERION_EVIDENCE`
records that in the same structure it records the proofs, so the gap is read
alongside them rather than found later.

The criterion cross-check map
-------------------------------
`CRITERION_EVIDENCE` binds each of ROADMAP Phase 5's six success criteria to the
named tests and named production symbols that prove it. The map is checked in
three directions:

  * against `.planning/ROADMAP.md` -- the criteria are PARSED off disk, so a
    criterion reworded or added upstream turns this file red rather than leaving
    a stale map that reads as complete;
  * against the test files -- every named test function must exist, so a
    refactor that deletes a proof breaks the gate loudly;
  * against `config/invariants.yaml` -- the criteria whose proof depends on a
    null governance key say which key, and the assertion fails once the key is
    SET, forcing the note to be re-read rather than left behind.

Nothing in this file supplies a governance number to production. Where a floor
or a ceiling is needed it is passed explicitly as a test argument and said out
loud, exactly as `tests/test_strategy_cascade.py` and
`tests/test_correlation_audit.py` do.
"""

from __future__ import annotations

import ast
import dataclasses
import datetime as dt
import json
import pathlib
import re
from decimal import Decimal
from typing import Any

import pytest

from agents.hypotheses import KPI_VOCABULARY, Hypothesis
from agents.roster import GROWTH_AGENT_ROLE, critic_roles, tactic_roles
from config import settings
from config.settings import InvariantNotSet
from learning.scorecards import (
    NotTheScoringRole,
    SelfAssessmentRefused,
    write_scorecard,
)
from orchestrator import agent_stage
from orchestrator.stages import strategy_stage
from orchestrator.stages.strategy_stage import (
    PIPELINE_TYPE,
    STAGE_CALENDAR,
    STAGE_CASCADE,
    STAGE_CRITIQUE,
    STAGE_NAMES,
    STAGE_TACTICS,
)
from orchestrator.state_machine import create_run, load_stages, resume_run
from strategy.allocator import (
    DESIGN_CYCLE_WEEKS,
    EXPLORATION_FLOOR_BAND,
    allocate_exploration_slots,
    build_week_calendar,
    design_cycle_window,
    design_week_index,
    exploration_slot_indices,
)
from strategy.cascade import expected_model_calls, plan_from_constraints
from strategy.correlation import (
    CorrelationCeilingNotConfigured,
    attribute_pairs,
    audit_calendar_correlation,
)
from tests.agent_fakes import RecordingQuery, success_stream
from tests.seeded_strategy import (
    SchemaRoutedQuery,
    asset_payload,
    channel_payload,
    narrative_only_payload,
    portfolio_payload,
    seed_strategy_inputs,
    tactic_payload,
    verdict_payload,
)

REPO_ROOT = pathlib.Path(__file__).resolve().parent.parent

#: THE SENTENCE NO SINGLE DOCSTRING IN THIS REPOSITORY CAN SAY.
#:
#: 05-VERIFICATION's finding, and the reason it is written HERE rather than in
#: one more test's docstring: every patch site is individually honest, and the
#: honesty does not add up on its own. Each one says "this test supplies the
#: floor itself". None of them can say what is only true collectively, because
#: none of them can see the others.
#:
#: NO CALENDAR HERE HAS EVER BEEN BUILT BY CODE THAT READ THE INVARIANT.
#: UPDATED 2026-09-12 (Stage 3): `exploration_floor` is now SET on disk (0.15),
#: so `resolve_exploration_floor()` -- still the FIRST statement of
#: `run_calendar` -- no longer raises. But the sentence above is STILL TRUE:
#: every cycle proof continues to SUPPLY its own floor via a patch rather than
#: read the set invariant, including both LIVE runs (05-01's tracer and 05-05's
#: degraded-live cycle). So the calendar leg of criterion 1 -- "to a populated
#: calendar with content items" -- and the whole of criterion 3 remain
#: demonstrated only by patched code, and both stay NOT proven. Setting the key
#: removed the structural refusal; it did not run an unpatched cycle (Stage 5.2).
#:
#: This is a disclosure, not an accusation. The patches are legitimate and were
#: so even before the key was set: the floor is a governance number REQ-008
#: reserves to an operator. What a green suite still cannot show, to anybody who
#: has not counted the patch sites, is a calendar built end to end on the
#: production invariant. That waits on one unpatched cycle.
#:
#: `test_every_cycle_proof_still_supplies_the_floor_rather_than_reading_the_invariant`
#: keeps this true rather than merely stated: it counts the patch sites across
#: the whole suite and requires this marker in every file that has one. When an
#: unpatched cycle finally runs (Stage 5.2), the patches come out and this note
#: retires.
CALENDAR_PROVEN_ONLY_UNDER_A_PATCHED_REFUSAL = (
    "NO CALENDAR HERE HAS EVER BEEN BUILT BY CODE THAT READ THE INVARIANT"
)

#: The floor the cycle proofs in this file supply to `run_calendar`.
#:
#: 0.20 is the midpoint of REQ-012's band, a TEST value; nothing in this file
#: writes it to disk. `exploration_floor` is now SET on disk (0.15), so the
#: production resolver no longer refuses -- but these proofs still PATCH it to a
#: known value so the allocation assertions have a fixed floor to check against,
#: rather than reading whatever the operator set. See
#: `CALENDAR_PROVEN_ONLY_UNDER_A_PATCHED_REFUSAL` for why that keeps criteria 1
#: and 3 not-proven until one cycle runs unpatched.
TEST_EXPLORATION_FLOOR = 0.20

#: Supplied EXPLICITLY wherever a correlation audit runs here.
#:
#: `pairwise_correlation_ceiling` is null too, and 0.3 is `[ASSUMED]` prose in
#: the invariants comment (05-RESEARCH Assumption A1). Whatever number an
#: operator eventually writes is a statement about how much attribute drift this
#: project tolerates; this argument is not that statement and must never be
#: quoted as one.
TEST_CORRELATION_CEILING = 0.3


# ---------------------------------------------------------------------------
# Doubles and helpers -- one channel, because the fan-out is proved elsewhere
# ---------------------------------------------------------------------------


def scripted_cycle(
    channels: int = 1, *, approving: bool = True, cited=()
) -> RecordingQuery:
    """
    Every scripted answer one `channels`-wide cycle consumes, in call order.

    Derived from the SAME roster functions the production loops walk, so the
    script cannot drift into answering one specialist's call with another's
    output -- which the schemas would refuse anyway, surfacing here as a red
    test rather than as a mis-attributed row.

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
        success_stream(verdict_payload(approving, role=role)) for role in critic_roles()
    ]
    for _ in range(channels):
        streams += [success_stream(tactic_payload(owner=role)) for role in tactic_roles()]
    return RecordingQuery(*streams)


def wire(monkeypatch, query):
    """Point the model seam at the script and supply the floor explicitly."""
    monkeypatch.setattr(agent_stage, "_default_query_fn", lambda: query)
    monkeypatch.setattr(
        strategy_stage, "resolve_exploration_floor", lambda: TEST_EXPLORATION_FLOOR
    )
    return query


def stage_row(conn, run_id: int, stage_name: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id, status, output_json FROM pipeline_stages "
        " WHERE run_id = %s AND stage_name = %s ORDER BY id LIMIT 1",
        (run_id, stage_name),
    ).fetchone()
    assert row is not None, f"no {stage_name!r} stage on run {run_id}"
    return {"id": int(row[0]), "status": str(row[1]), "output": row[2] or {}}


def lineage(conn, strategy_id: int) -> list[str]:
    """Levels from this row to the root. A walk, so an orphan reads as a root."""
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


@dataclasses.dataclass(frozen=True)
class RanCycle:
    """What one completed seeded cycle left behind."""

    seed: Any
    run_id: int
    query: RecordingQuery


def run_seeded_cycle(conn, monkeypatch, *, approving: bool = True) -> RanCycle:
    """
    Seed CONSTRUCTED findings and drive one whole cycle through the real machine.

    `create_run` + `resume_run`, not a hand-rolled chain of function calls: a
    direct chain would pass while the stage registration, the claim guard or the
    output_json round-trip were broken, which is the seam 05-03 measured (21
    unit tests green, 5 seam tests red, on a deleted call).
    """
    seed = seed_strategy_inputs(conn)
    query = wire(
        monkeypatch,
        scripted_cycle(1, approving=approving, cited=seed.finding_ids),
    )
    run_id = create_run(conn, seed.asset_id, PIPELINE_TYPE, STAGE_NAMES)
    assert resume_run(conn, run_id) == "completed"
    return RanCycle(seed=seed, run_id=run_id, query=query)


# ---------------------------------------------------------------------------
# 1. The seeded mechanism cycle -- criterion 1, end to end, CONSTRUCTED inputs
# ---------------------------------------------------------------------------


def test_the_seeded_cycle_carries_constructed_findings_to_a_populated_calendar(
    clean_b5_tables, monkeypatch
):
    """
    Criterion 1's mechanism, read back out of the DATABASE, not out of returns.

    CONSTRUCTED INPUTS. Every research finding here was written by hand in
    `tests/seeded_strategy.py` and every model answer is a dictionary in this
    file. This test is evidence about the cascade's WIRING. It is not evidence
    about live behaviour, and the degraded-live leg below exists because it
    cannot be.

    Read back from the database rather than from the stage return values,
    because a stage that returns a correct-looking dict having written nothing
    is exactly the failure a pipeline test is for.
    """
    conn = clean_b5_tables
    ran = run_seeded_cycle(conn, monkeypatch)
    seed = ran.seed

    # -- the four stages all completed, in order, once each ------------------
    stages = load_stages(conn, ran.run_id)
    assert [s["stage_name"] for s in stages] == STAGE_NAMES
    assert {s["status"] for s in stages} == {"completed"}

    # -- three strategy levels, chained, each with a real hypothesis ---------
    rows = conn.execute(
        "SELECT level, id, parent_version_id, channel_id, created_by_agent, "
        "       hypotheses_json, constraints_json, evidence_refs "
        "  FROM strategies WHERE asset_id = %s ORDER BY id",
        (seed.asset_id,),
    ).fetchall()
    assert [r[0] for r in rows] == ["portfolio", "asset", "channel"]
    portfolio, asset_row, channel_row = rows
    assert portfolio[2] is None
    assert asset_row[2] == portfolio[1]
    assert channel_row[2] == asset_row[1]
    assert channel_row[3] == seed.channel_id
    assert [r[4] for r in rows] == ["cmo", "smm", "smm"]
    assert lineage(conn, channel_row[1]) == ["channel", "asset", "portfolio"]

    for level, _id, _parent, _channel, _agent, hypotheses, constraints, _ev in rows:
        assert hypotheses, f"the {level} level stored no hypothesis"
        for raw in hypotheses:
            model = Hypothesis.model_validate(raw)
            assert model.target_kpi in KPI_VOCABULARY
            assert 0.0 <= model.threshold <= 1.0
            assert model.evaluation_window_days >= 1
        assert constraints, f"the {level} level stored no constraints"

    # The CMO's evidence is what it CITED (WR-02), which this script's answer
    # says is every finding it was handed.
    assert sorted(portfolio[7] or []) == sorted(seed.finding_ids)

    # -- five verdicts, recorded, and the round enforced ---------------------
    critique = stage_row(conn, ran.run_id, STAGE_CRITIQUE)["output"]
    assert critique["enforced"] is True
    assert [v["agent_role"] for v in critique["verdicts"]] == list(critic_roles())
    assert len(critique["verdicts"]) == len(critic_roles()) == 6
    assert critique["approved"] is True

    # -- and the consequence covers exactly what the round covered (CR-03) ---
    #
    # This assertion used to read `set(activated.values()) == {"activated"}`
    # over four rows, which pinned the defect: the round reviews the PORTFOLIO
    # draft and nothing else, while activation promoted the asset and channel
    # rows too -- SMM-authored constraints, shown to no specialist, reaching
    # `active` and then broadcast wholesale to all four tactic specialists.
    assert critique["activated"] == {str(portfolio[1]): "activated"}
    assert sorted(critique["unreviewed_levels"].values()) == [
        "asset",
        f"channel:{seed.channel_id}",
    ]
    for row_id in critique["unreviewed_levels"]:
        assert critique["activation_refusals"][row_id].startswith("not_reviewed:")
    assert dict(
        conn.execute(
            "SELECT level, status FROM strategies WHERE asset_id = %s",
            (seed.asset_id,),
        ).fetchall()
    ) == {"portfolio": "active", "asset": "draft", "channel": "draft"}

    # The unclaimed-key scan now runs at every level, not just the reviewed one.
    assert set(critique["unclaimed_constraint_keys_by_level"]) == {
        "portfolio",
        "asset",
        f"channel:{seed.channel_id}",
    }

    # -- one tactic per specialist domain ------------------------------------
    tactics = conn.execute(
        "SELECT owner_agent FROM tactics t "
        "  JOIN strategies s ON s.id = t.strategy_id "
        " WHERE s.id = %s ORDER BY owner_agent",
        (channel_row[1],),
    ).fetchall()
    assert [t[0] for t in tactics] == sorted(tactic_roles())

    # -- a populated calendar, every item with its attributes row ------------
    items = conn.execute(
        "SELECT id, is_exploration, planned_for, tactic_id FROM content_items "
        " WHERE asset_id = %s ORDER BY planned_for, id",
        (seed.asset_id,),
    ).fetchall()
    plan = plan_from_constraints(
        strategy_stage._strategy_of_this_run(
            conn, ran.run_id, level="channel", channel_id=seed.channel_id
        )
    )
    assert len(items) == plan.posts_per_week >= 1
    orphans = conn.execute(
        "SELECT count(*) FROM content_items ci "
        "  LEFT JOIN content_attributes ca ON ca.content_item_id = ci.id "
        " WHERE ci.asset_id = %s AND ca.content_item_id IS NULL",
        (seed.asset_id,),
    ).fetchone()[0]
    assert orphans == 0

    # -- one ledger reservation per model call site, and no more -------------
    ledger = conn.execute(
        "SELECT agent_role, ref_id FROM cost_ledger WHERE asset_id = %s ORDER BY id",
        (seed.asset_id,),
    ).fetchall()
    assert len(ledger) == expected_model_calls(1) == len(ran.query.calls), (
        "every model call writes its reservation BEFORE the call; a mismatch is "
        "either an unledgered call site or a reservation nobody spent"
    )
    assert {r[0] for r in ledger} == {"cmo", "smm"} | set(critic_roles()) | set(
        tactic_roles()
    )


def test_the_cycles_exploration_quota_is_the_one_the_calendar_stage_recorded(
    clean_b5_tables, monkeypatch
):
    """
    Criterion 3 inside the cycle -- and the DB is cross-checked against the
    stage's own record, which is the only version a later flip cannot forge.

    A count read only off `content_items` is satisfied by any week whose flags
    happen to land in band, including one somebody flipped after construction.
    So three things are asserted together: the share the CALENDAR STAGE recorded
    at completion time is in REQ-012's band, the database agrees with that
    record, and the exploring slots sit exactly where `exploration_slot_indices`
    puts them -- evenly spread, not clustered on a Monday.
    """
    conn = clean_b5_tables
    ran = run_seeded_cycle(conn, monkeypatch)
    seed = ran.seed

    recorded = stage_row(conn, ran.run_id, STAGE_CALENDAR)["output"]
    assert recorded["floor"] == TEST_EXPLORATION_FLOOR
    by_channel = recorded["by_channel"][str(seed.channel_id)]
    assert by_channel["reused"] is False

    slots = int(by_channel["slots"])
    recorded_exploring = int(by_channel["exploration_slots"])
    low, high = EXPLORATION_FLOOR_BAND
    assert recorded_exploring == allocate_exploration_slots(
        slots, TEST_EXPLORATION_FLOOR
    )
    assert low <= recorded_exploring / slots <= high + (1.0 / slots), (
        f"{recorded_exploring} of {slots} is outside REQ-012's band allowing "
        f"only for math.ceil rounding on a short week"
    )

    rows = conn.execute(
        "SELECT id, is_exploration FROM content_items "
        " WHERE asset_id = %s ORDER BY planned_for, id",
        (seed.asset_id,),
    ).fetchall()
    assert len(rows) == slots
    assert [int(r[0]) for r in rows] == [int(i) for i in by_channel["content_item_ids"]]

    exploring_now = {index for index, row in enumerate(rows) if row[1]}
    assert len(exploring_now) == recorded_exploring, (
        "the database disagrees with what the calendar stage recorded at "
        "completion time -- a flag was changed after construction"
    )
    assert exploring_now == set(exploration_slot_indices(slots, recorded_exploring))


def test_every_content_item_the_cycle_wrote_has_its_attributes_row(
    clean_b5_tables, monkeypatch
):
    """
    Criterion 4's first half, from the cycle level.

    The publish-side refusal is `tests/test_attributes_before_publish.py`'s; what
    this asserts is the other half of the same claim -- that the path which
    CREATES an item creates its attributes row too, so the refusal is a guard
    against a broken producer rather than a wall the normal path runs into.
    """
    conn = clean_b5_tables
    ran = run_seeded_cycle(conn, monkeypatch)

    pairs = conn.execute(
        "SELECT ci.id, ca.content_item_id FROM content_items ci "
        "  LEFT JOIN content_attributes ca ON ca.content_item_id = ci.id "
        " WHERE ci.asset_id = %s ORDER BY ci.id",
        (ran.seed.asset_id,),
    ).fetchall()
    assert pairs, "the cycle produced no content items to check"
    missing = [int(row[0]) for row in pairs if row[1] is None]
    assert missing == [], f"content items with no attributes row: {missing}"

    # Every categorical column is populated -- a row of NULLs would satisfy a
    # bare existence check and be unmeasurable in the REQ-021 audit.
    nulls = conn.execute(
        "SELECT count(*) FROM content_attributes ca "
        "  JOIN content_items ci ON ci.id = ca.content_item_id "
        " WHERE ci.asset_id = %s AND ("
        "   ca.hook_type IS NULL OR ca.format IS NULL OR "
        "   ca.topic_cluster IS NULL OR ca.cta_type IS NULL OR "
        "   ca.length_bucket IS NULL OR ca.time_block IS NULL)",
        (ran.seed.asset_id,),
    ).fetchone()[0]
    assert nulls == 0


def test_the_critique_round_is_a_stage_the_pipeline_cannot_quietly_drop(
    clean_b5_tables, monkeypatch
):
    """
    The five verdicts as the ONLY thing that can fail. Recorded survivor, closed.

    The plan asked for a mutation that "skips the critique stage in the pipeline
    list -- the verdicts assertion must fail". Removing `STAGE_CRITIQUE` from
    `STAGE_NAMES` turned seven tests in this file red and NOT ONE of them on the
    verdicts assertion: every failure was `'failed' != 'completed'`, because the
    positional script's five verdict answers were then consumed by the four
    tactic calls, which refused them as `TacticOutput`s. The suite noticed the
    mutation without naming it -- 05-04's K/K2 shape exactly, and closed the same
    way, with a new direct test rather than a reshaped assertion.

    `SchemaRoutedQuery` answers by what was ASKED, so a run missing the critique
    stage still completes and still writes strategies, tactics and a calendar.
    What it cannot do is produce five verdicts, so that is the only assertion
    left that can go red.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    query = SchemaRoutedQuery()
    monkeypatch.setattr(agent_stage, "_default_query_fn", lambda: query)
    monkeypatch.setattr(
        strategy_stage, "resolve_exploration_floor", lambda: TEST_EXPLORATION_FLOOR
    )
    run_id = create_run(conn, seed.asset_id, PIPELINE_TYPE, STAGE_NAMES)

    assert resume_run(conn, run_id) == "completed", (
        "this double answers every call correctly, so a run that does not "
        "complete has a fault unrelated to the claim below"
    )

    names = [s["stage_name"] for s in load_stages(conn, run_id)]
    assert STAGE_CRITIQUE in names, (
        "the pipeline ran to completion with no critique stage: five specialist "
        "reviews and the activation gate were skipped and nothing else noticed"
    )
    critique = stage_row(conn, run_id, STAGE_CRITIQUE)["output"]
    assert [v["agent_role"] for v in critique["verdicts"]] == list(critic_roles())
    assert len(critique["verdicts"]) == 6

    # Activation is downstream of the round, so its absence has the same shape.
    # Asserted on the PORTFOLIO row specifically: since CR-03 the round's
    # consequence reaches exactly the level the round reviewed, and the asset
    # and channel rows stay `draft` on a passing run as well as a blocked one.
    # A `DISTINCT status == {"active"}` assertion would now be asserting the
    # bug rather than the fix.
    by_level = dict(
        conn.execute(
            "SELECT level, status FROM strategies WHERE asset_id = %s",
            (seed.asset_id,),
        ).fetchall()
    )
    assert by_level["portfolio"] == "active", (
        "the critique stage ran but its consequence did not: nothing promoted "
        "the draft the five specialists reviewed"
    )


def test_the_calendar_stage_refuses_while_the_exploration_floor_is_null(
    clean_b5_tables, monkeypatch
):
    """
    The other half of criterion 3: the calendar fails closed when the floor is
    unavailable, while the strategy work above it survives.

    UPDATED 2026-09-12 (Stage 3): exploration_floor is now SET on disk, so the
    refusal can no longer come from the real null key -- the resolver is patched
    to RAISE instead, which is the same failure run_calendar saw when the key
    was null. The cascade, critique and tactics stages still complete and their
    rows stay on disk: a fail-closed governance number stops the calendar, not
    the strategy work above it.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    # One script for the whole run. A `lambda: scripted_cycle(1)` here would hand
    # every call a FRESH script and so answer every call with the portfolio
    # payload -- the run would fail at the tactics stage for a reason that has
    # nothing to do with the floor.
    query = scripted_cycle(1)
    monkeypatch.setattr(agent_stage, "_default_query_fn", lambda: query)

    # The key is set on disk now; force it null through the one reader every
    # getter routes through, so the production resolve_exploration_floor() raises
    # the SAME InvariantNotSet it did when the key was null -- and the real
    # refusal message still names the key, so the dead-letter assertion below
    # stays meaningful. Done via load_invariants rather than by patching
    # resolve_exploration_floor, so this refusal is NOT counted as a floor-SUPPLY
    # patch by the census test below (it forces a refusal, it does not supply).
    _forced = dict(settings.load_invariants(refresh=True))
    _forced["exploration_floor"] = None
    monkeypatch.setattr(settings, "load_invariants", lambda **_: _forced)
    run_id = create_run(conn, seed.asset_id, PIPELINE_TYPE, STAGE_NAMES)

    assert resume_run(conn, run_id) == "failed"

    calendar = stage_row(conn, run_id, STAGE_CALENDAR)
    assert calendar["status"] == "failed"
    dead = conn.execute(
        "SELECT error_payload FROM dead_letter WHERE stage_id = %s", (calendar["id"],)
    ).fetchall()
    assert len(dead) == 1
    assert "exploration_floor" in json.dumps(dead[0][0]), (
        "the refusal must name the invariants key, or an operator reading the "
        "dead letter cannot tell which number is missing"
    )

    assert conn.execute("SELECT count(*) FROM content_items").fetchone()[0] == 0
    levels = conn.execute(
        "SELECT level, count(*) FROM strategies WHERE asset_id = %s "
        "GROUP BY level ORDER BY level",
        (seed.asset_id,),
    ).fetchall()
    assert levels == [("asset", 1), ("channel", 1), ("portfolio", 1)]
    assert conn.execute("SELECT count(*) FROM tactics").fetchone()[0] == len(
        tactic_roles()
    )


# ---------------------------------------------------------------------------
# 2. Criterion 5, over the calendar this cycle actually produced
# ---------------------------------------------------------------------------


def test_the_cycles_own_quarter_passes_a_supplied_ceiling_and_refuses_without_one(
    clean_b5_tables, monkeypatch
):
    """
    The pass and the null-state refusal asserted SIDE BY SIDE, deliberately.

    Apart, the first reads as "criterion 5 is met". Together they say what is
    actually true: the design measures well below the assumed ceiling, and there
    is no ceiling on the production path to measure it against, because nobody
    has ever chosen one.

    The quarter is grown from the cycle's OWN week -- same channel, same tactic,
    same vocabulary -- extended across the design cycle that week belongs to, so
    what is audited contains the week the pipeline planned rather than a
    parallel one built for the audit.
    """
    conn = clean_b5_tables
    ran = run_seeded_cycle(conn, monkeypatch)
    seed = ran.seed

    recorded = stage_row(conn, ran.run_id, STAGE_CALENDAR)["output"]
    by_channel = recorded["by_channel"][str(seed.channel_id)]
    planned_week = dt.datetime.fromisoformat(recorded["week_start"])
    slots = int(by_channel["slots"])
    tactic_id = int(by_channel["tactic_id"])

    channel_strategy = strategy_stage._strategy_of_this_run(
        conn, ran.run_id, level="channel", channel_id=seed.channel_id
    )
    vocabulary = plan_from_constraints(channel_strategy).vocabulary

    # Align the audit to the complete design cycle the planned week sits in.
    week_index = design_week_index(planned_week)
    first, _next = design_cycle_window(week_index)
    quarter_start = planned_week - dt.timedelta(weeks=week_index - first)
    quarter_end = quarter_start + dt.timedelta(weeks=DESIGN_CYCLE_WEEKS)

    for offset in range(DESIGN_CYCLE_WEEKS):
        week_start = quarter_start + dt.timedelta(weeks=offset)
        if week_start == planned_week:
            continue  # the pipeline already wrote this one
        build_week_calendar(
            conn,
            asset_id=seed.asset_id,
            channel_id=seed.channel_id,
            tactic_id=tactic_id,
            week_start=week_start,
            slots=slots,
            vocabulary=vocabulary,
            floor=TEST_EXPLORATION_FLOOR,
        )

    audit = audit_calendar_correlation(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        # The channel's OWN declared vocabulary -- the one the SMM call above
        # produced and the one `build_week_calendar` drew from. WR-06: an audit
        # scoped to the asset, or handed no levels, would not be measuring this
        # channel's design.
        vocabulary=vocabulary,
        start=quarter_start,
        end=quarter_end,
        ceiling=TEST_CORRELATION_CEILING,
    )
    assert audit.channel_id == seed.channel_id
    assert audit.items == slots * DESIGN_CYCLE_WEEKS
    assert len(audit.pairs) == 15 == len(attribute_pairs())
    assert audit.unmeasurable == ()
    assert audit.offenders == (), audit.describe()
    assert audit.passed
    assert audit.worst is not None and audit.worst.value < TEST_CORRELATION_CEILING

    # ...and the same audit, same rows, with nothing supplied.
    with pytest.raises(CorrelationCeilingNotConfigured) as refusal:
        audit_calendar_correlation(
            conn,
            asset_id=seed.asset_id,
            channel_id=seed.channel_id,
            vocabulary=vocabulary,
            start=quarter_start,
            end=quarter_end,
        )
    assert "pairwise_correlation_ceiling" in str(refusal.value)
    assert settings.load_invariants()["pairwise_correlation_ceiling"] is None, (
        "the ceiling has been set -- this test's framing, and criterion 5's "
        "entry in CRITERION_EVIDENCE, both need rewriting"
    )


# ---------------------------------------------------------------------------
# 3. Criterion 6, exercised in the cycle's context rather than only in isolation
# ---------------------------------------------------------------------------


def test_only_growth_may_write_a_scorecard_for_the_agents_this_cycle_ran(
    clean_b5_tables, monkeypatch
):
    """
    Criterion 6 against the roles a real cycle just used, not against a list.

    `tests/test_scorecard_writer.py` owns the AST single-writer scan and the
    refusal family. What this adds is the integration reading: the agents that
    actually wrote rows in this run are gradeable by Growth and by nobody else,
    and Growth is not gradeable through the same door.
    """
    conn = clean_b5_tables
    ran = run_seeded_cycle(conn, monkeypatch)
    asset_id = ran.seed.asset_id

    ran_roles = {
        str(row[0])
        for row in conn.execute(
            "SELECT DISTINCT agent_role FROM cost_ledger WHERE asset_id = %s",
            (asset_id,),
        ).fetchall()
    }
    assert GROWTH_AGENT_ROLE in ran_roles, (
        "this cycle never invoked Growth, so it cannot exercise the boundary"
    )
    subjects = sorted(ran_roles - {GROWTH_AGENT_ROLE})
    assert subjects, "this cycle invoked nobody but Growth"

    for subject in subjects:
        row_id = write_scorecard(
            conn,
            scored_by=GROWTH_AGENT_ROLE,
            agent_role=subject,
            asset_id=asset_id,
            period="2026-09",
            kpi_json={"n": 0, "note": "constructed cycle, no matured outcomes"},
        )
        assert row_id > 0

        # The same subject, graded by itself: refused.
        with pytest.raises(NotTheScoringRole):
            write_scorecard(
                conn,
                scored_by=subject,
                agent_role=subject,
                asset_id=asset_id,
                period="2026-09",
                kpi_json={"n": 0},
            )

    # And Growth cannot be graded through the door it grades everyone else with.
    with pytest.raises(SelfAssessmentRefused):
        write_scorecard(
            conn,
            scored_by=GROWTH_AGENT_ROLE,
            agent_role=GROWTH_AGENT_ROLE,
            asset_id=asset_id,
            period="2026-09",
            kpi_json={"n": 0},
        )

    written = conn.execute(
        "SELECT agent_role FROM agent_scorecards WHERE asset_id = %s ORDER BY id",
        (asset_id,),
    ).fetchall()
    assert [r[0] for r in written] == subjects


# ---------------------------------------------------------------------------
# 4. Criterion 2 at the pipeline level -- the schema gate, end to end
# ---------------------------------------------------------------------------


def test_a_narrative_only_cmo_answer_leaves_every_table_empty(
    clean_b5_tables, monkeypatch
):
    """
    Criterion 2, from the cycle level: no strategy, no tactic, no calendar.

    `tests/test_hypotheses.py` proves the object cannot be CONSTRUCTED and
    `tests/test_strategy_cascade.py` proves the cascade stage dead-letters. What
    this adds is the whole-pipeline consequence: the three downstream stages
    never run, so a narrative month produces no governance at all rather than a
    calendar hanging off a strategy nobody could disprove.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)
    wire(monkeypatch, RecordingQuery(success_stream(narrative_only_payload())))
    run_id = create_run(conn, seed.asset_id, PIPELINE_TYPE, STAGE_NAMES)

    assert resume_run(conn, run_id) == "failed"

    cascade = stage_row(conn, run_id, STAGE_CASCADE)
    assert cascade["status"] == "failed"
    dead = conn.execute(
        "SELECT error_payload FROM dead_letter WHERE stage_id = %s", (cascade["id"],)
    ).fetchall()
    assert len(dead) == 1
    assert "schema_validation_failed" in json.dumps(dead[0][0])

    for table in ("strategies", "tactics", "content_items", "content_attributes"):
        count = conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
        assert count == 0, f"{table} has {count} rows after a refused strategy"

    downstream = {
        s["stage_name"]: s["status"]
        for s in load_stages(conn, run_id)
        if s["stage_name"] != STAGE_CASCADE
    }
    assert downstream == {
        STAGE_CRITIQUE: "pending",
        STAGE_TACTICS: "pending",
        STAGE_CALENDAR: "pending",
    }


# ---------------------------------------------------------------------------
# 5. The degraded-live cycle -- real models, the research Phase 4 can produce
# ---------------------------------------------------------------------------
#
# What this leg is and is not, before anybody quotes it:
#
#   REAL       the three `trend_signals` rows, staged by `snapshot_trends`
#              through the production fetch/parse/stage path from the response
#              bodies captured live from TikTok Creative Center on 2026-09-04
#              (`tests/fixtures/research/creative_center/`, verbatim HTTP).
#   REAL       the one `research_findings` row: `deliver_digest`'s own output,
#              written by the production digest, with its empty sections named
#              in its own text.
#   REAL       every model call. Sonnet and Haiku, live, through the production
#              seams and the production budget ceilings.
#   REAL       the state machine. `create_run` then `resume_run`.
#   EMPTY      competitor outliers, recurring patterns, own performance -- and
#              each empty section says WHY in the digest body rather than
#              reading like a quiet week.
#   SUPPLIED   the exploration floor. `exploration_floor` is null; this test
#              passes 0.20 and says so, exactly like every other test here.
#
# So it is a DEGRADED-live cycle. A healthy-live one -- research sections
# populated because the research ran -- is not proven by this or anything else,
# and `CRITERION_EVIDENCE[1].not_proven` says so in the same file.


#: The captured envelope the staged trend rows come from. Named as a constant
#: so the provenance travels with the test rather than living in a comment.
LIVE_CAPTURED_TRENDS = (
    "tests/fixtures/research/creative_center/hashtag_list_30d_us.json"
)


def seed_degraded_research(conn, asset_id: int):
    """
    Stage the research Phase 4 can genuinely produce today, and nothing else.

    Three real trend rows through the production staging path, then the
    production digest -- with the three sources that CANNOT run declared as
    `SkippedSource`s, which is what makes their empty sections read as degraded
    rather than as findings. Returns (finding_id, digest_body).

    The skips are not decoration. 04-VERIFICATION measured this exact hazard:
    "no competitor post above 1.0x its own median" is a true sentence when the
    scraper ran and a lie by omission when it never opened a browser, and the
    bytes are identical either way.
    """
    from connectors.fakes import FakeNotificationPort
    from connectors.fakes.fake_creative_center import FakeCreativeCenter
    from research.creative_center import snapshot_trends
    from research.digest import SCRAPE_SOURCE, deliver_digest
    from research.tagging import TAGGING_SOURCE

    snapshot = snapshot_trends(conn, client=FakeCreativeCenter().client())
    assert snapshot.written_ids, "no trend row was staged; the leg has no real input"

    skipped = [
        _skipped(
            SCRAPE_SOURCE,
            "no_residential_proxy",
            "Competitor scraping needs a residential proxy nobody has bought "
            "(04-VERIFICATION criterion 3, clause 1). No competitor post was "
            "fetched this cycle.",
        ),
        _skipped(
            "competitor_scoring",
            "competitor_median_min_n_null",
            "Outlier scoring refuses while competitor_median_min_n is null in "
            "config/invariants.yaml, so no competitor finding can be produced "
            "even from posts that were fetched.",
        ),
        _skipped(
            TAGGING_SOURCE,
            "no_untagged_posts",
            "No competitor post exists to tag, because the scrape above did "
            "not run. Pattern trust floors therefore have nothing to measure.",
        ),
    ]

    notifier = FakeNotificationPort()
    finding_id, model = deliver_digest(
        conn, asset_id, notifier, skipped_sources=skipped
    )
    assert model.trends, "the digest saw no trend rows"
    assert not model.competitor_outliers
    assert not model.trusted_patterns
    assert not model.own_performance

    body = conn.execute(
        "SELECT summary FROM research_findings WHERE id = %s", (finding_id,)
    ).fetchone()[0]
    return finding_id, body


def _skipped(source: str, reason: str, detail: str):
    from research.digest import SkippedSource

    return SkippedSource(source=source, reason=reason, detail=detail)


@pytest.mark.slow
def test_live_degraded_cycle_runs_on_the_research_phase_4_can_produce_today(
    clean_b5_tables, monkeypatch
):
    """
    A whole cascade against REAL models on REAL, SPARSE research. Spends money.

    Budget: `expected_model_calls(1)` == 12 calls at the production ceilings.
    The ceilings are NOT lowered for this run, deliberately. 05-01's run 1
    proved what a guessed-low ceiling does -- a $0.30 critique ceiling refused a
    normal call, and the refusal arrives as `ResultError` with no
    `ResultMessage`, so `on_cost` never fires and the ledger keeps the
    reservation with `strategy.model_cost_unmeasured` written beside it. The
    $0.60 figure in `strategy/cascade.py` is already derived from the highest
    single-call cost ever measured ($0.29) times the observed ~3x run-to-run
    variance; re-deriving a smaller one here would be inventing a number.

    ONE channel, not two. The multi-channel fan-out is proven mechanically at
    one, two and three channels in `tests/test_strategy_stage_full.py`; what
    only a live run can establish is whether real models clear the REQ-011 gate
    and produce coherent constraints on sparse input, and that is answered at
    one channel for two thirds of the money. Recorded as a choice, not as the
    only shape the formula allows.

    The measured cost printed below is a MEASUREMENT of this run on this day.
    Nothing in the codebase may read it as a constant -- the same call varied
    nearly 3x between two 05-01 runs minutes apart.
    """
    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn, with_findings=False)
    assert (
        conn.execute("SELECT count(*) FROM research_findings").fetchone()[0] == 0
    ), "this leg seeds NO constructed findings; the digest below is the only one"

    finding_id, digest_body = seed_degraded_research(conn, seed.asset_id)

    # The degradation is NAMED, per source, in the artefact the CMO will read.
    assert "COMPETITOR SCRAPE SKIPPED THIS RUN" in digest_body
    assert "no_residential_proxy" in digest_body
    assert "TAGGING DID NOT COMPLETE THIS RUN" in digest_body
    assert "No publication has passed its maturation window" in digest_body
    assert "TRENDS" in digest_body

    monkeypatch.setattr(
        strategy_stage, "resolve_exploration_floor", lambda: TEST_EXPLORATION_FLOOR
    )
    run_id = create_run(conn, seed.asset_id, PIPELINE_TYPE, STAGE_NAMES)

    status = resume_run(conn, run_id)
    if status != "completed":
        failures = conn.execute(
            "SELECT s.stage_name, d.error_payload FROM dead_letter d "
            "  JOIN pipeline_stages s ON s.id = d.stage_id "
            " WHERE s.run_id = %s ORDER BY d.id",
            (run_id,),
        ).fetchall()
        raise AssertionError(f"the degraded-live cascade did not complete: {failures}")

    # -- the cascade read the DEGRADED digest and nothing else ---------------
    rows = conn.execute(
        "SELECT level, id, parent_version_id, created_by_agent, hypotheses_json, "
        "       constraints_json, evidence_refs, status "
        "  FROM strategies WHERE asset_id = %s ORDER BY id",
        (seed.asset_id,),
    ).fetchall()
    assert [r[0] for r in rows] == ["portfolio", "asset", "channel"]
    portfolio, asset_row, channel_row = rows
    assert asset_row[2] == portfolio[1] and channel_row[2] == asset_row[1]
    # `evidence_refs` is now the CITATION, not the transcript (WR-02): what the
    # live CMO said it used, refused outright if it names anything it was not
    # shown. A SUBSET assertion rather than equality, because whether a real
    # model cites the one row it was handed is a fact about the model -- and
    # the consequence of citing nothing is asserted below, where it belongs:
    # an unevidenced strategy is not promotable.
    cited_refs = [int(x) for x in (portfolio[6] or [])]
    # `deliver_digest` persists the monolithic digest PLUS per-section
    # structured rows (one per trend, plus the housekeeping row -- the
    # 2026-09-11 write-side fix that stops strategy reading only skip lines),
    # and the CMO is shown all of them. Any of those ids is legitimate
    # evidence; anything else is a fabrication `record_cited_evidence` should
    # already have refused.
    given = {
        r[0]
        for r in conn.execute(
            "SELECT id FROM research_findings WHERE asset_id = %s OR asset_id IS NULL",
            (seed.asset_id,),
        ).fetchall()
    }
    assert finding_id in given
    assert set(cited_refs) <= given, (
        "the portfolio strategy cites evidence other than the digest rows "
        "this cycle was given"
    )
    print(f"\nDEGRADED-LIVE PORTFOLIO evidence_refs (CITED): {cited_refs}")

    # -- REQ-011 survived a LIVE model at every level, on sparse input --------
    for level, _id, _parent, _agent, hypotheses, constraints, _ev, _status in rows:
        assert hypotheses, f"the {level} level came back with no hypothesis"
        for raw in hypotheses:
            model = Hypothesis.model_validate(raw)
            assert model.target_kpi in KPI_VOCABULARY, (
                "a KPI outside the closed vocabulary cannot be stored, so this "
                "would already have dead-lettered -- asserted anyway because "
                "the claim is about what the ROW contains"
            )
            assert 0.0 <= model.threshold <= 1.0
            assert 1 <= model.evaluation_window_days <= 180
        assert constraints

    # -- the round ran and the drafts were promoted --------------------------
    critique = stage_row(conn, run_id, STAGE_CRITIQUE)["output"]
    assert len(critique["verdicts"]) == len(critic_roles())
    print("\nDEGRADED-LIVE PORTFOLIO CONSTRAINTS (what a real CMO returned):")
    print(json.dumps(portfolio[5], indent=2, sort_keys=True, default=str))
    print("\nDEGRADED-LIVE PORTFOLIO HYPOTHESES:")
    print(json.dumps(portfolio[4], indent=2, sort_keys=True, default=str))
    print("\nDEGRADED-LIVE CRITIQUE VERDICTS (real models, sparse input):")
    for verdict in critique["verdicts"]:
        print(
            f"  {verdict['agent_role']:<18} approves={verdict['approves']} "
            f"conflicts={verdict['conflicts']}"
        )
    print(f"  approved={critique['approved']}")
    # Added after the two runs recorded in 05-05-SUMMARY.md, so those two have
    # no figure for it. A live CMO nests keys under domain names it invents, and
    # `slice_constraints_for` is fail-closed: a key nobody owns reaches NO critic
    # and is reported here rather than broadcast to all five.
    print(f"  unclaimed constraint keys: {critique['unclaimed_constraint_keys']}")

    # The per-LEVEL unclaimed scan (CR-03). The line above reports the
    # portfolio's, which is the document the round reviewed; the SMM invents
    # domain keys of its own at the asset and channel levels too, and those
    # reach all four tactic specialists wholesale while reaching no critic.
    # Against a live model this is the interesting figure of the two.
    print(
        "  unclaimed constraint keys BY LEVEL: "
        f"{critique['unclaimed_constraint_keys_by_level']}"
    )

    # The CONSEQUENCE must follow the verdict, whichever way a live model went.
    #
    # Deliberately not pinned to `approved is True`. Whether five real critics
    # approve a strategy written off three trend rows is a fact about the models
    # and the input, and a test that demanded approval would be asserting the
    # models are agreeable rather than that the gate works. What must hold
    # either way is that activation obeys the round -- and since CR-03 that
    # means it covers exactly the level the round covered: a passing round
    # promotes the PORTFOLIO draft the five specialists were shown and records
    # every other level as unreviewed, a blocked one leaves every level
    # reviewable, and NEITHER stops the tactics or the calendar.
    by_level = dict(
        conn.execute(
            "SELECT level, status FROM strategies WHERE asset_id = %s",
            (seed.asset_id,),
        ).fetchall()
    )
    if critique["approved"] and cited_refs:
        assert by_level["portfolio"] == "active"
        assert critique["activated"] == {str(portfolio[1]): "activated"}
        assert critique["unreviewed_levels"], (
            "a live cascade wrote an asset and a channel level; if neither is "
            "recorded as unreviewed then activation has silently widened again"
        )
        for level, status in by_level.items():
            if level != "portfolio":
                assert status == "draft", (
                    f"the {level} level reached {status!r} on a critique that "
                    f"only ever saw the portfolio draft"
                )
        for row_id in critique["unreviewed_levels"]:
            assert critique["activation_refusals"][row_id].startswith(
                "not_reviewed:"
            )
    elif critique["approved"]:
        # Approved, but the live CMO cited no research. An unevidenced strategy
        # is not promotable, and `activate_strategy` says exactly that rather
        # than letting the CHECK constraint surface as a Postgres error.
        assert set(by_level.values()) == {"draft"}
        assert critique["activation_refusals"][str(portfolio[1])].startswith(
            "no_evidence:"
        )
    else:
        assert set(by_level.values()) == {"draft"}, (
            "the round blocked but a level was promoted anyway -- the critique "
            "would then be a control that records rather than one that acts"
        )
        assert critique["blocked_by"]["conflicts"], (
            "a blocked round with no recorded conflict gives an operator "
            "nothing to act on"
        )
        assert critique["activation_refusals"] == {
            "*": "critique blocked; every level stays draft and reviewable"
        }

    # -- tactics and a calendar came out the other end -----------------------
    tactics = conn.execute(
        "SELECT owner_agent FROM tactics t "
        "  JOIN strategies s ON s.id = t.strategy_id "
        " WHERE s.asset_id = %s ORDER BY owner_agent",
        (seed.asset_id,),
    ).fetchall()
    assert [t[0] for t in tactics] == sorted(tactic_roles())

    items, exploring = conn.execute(
        "SELECT count(*), count(*) FILTER (WHERE is_exploration) "
        "  FROM content_items WHERE asset_id = %s",
        (seed.asset_id,),
    ).fetchone()
    assert items >= 1
    low, high = EXPLORATION_FLOOR_BAND
    assert low <= exploring / items <= high + (1.0 / items)
    orphans = conn.execute(
        "SELECT count(*) FROM content_items ci "
        "  LEFT JOIN content_attributes ca ON ca.content_item_id = ci.id "
        " WHERE ci.asset_id = %s AND ca.content_item_id IS NULL",
        (seed.asset_id,),
    ).fetchone()[0]
    assert orphans == 0

    # -- measured cost, or a recorded absence. Never an estimate. ------------
    ledger = conn.execute(
        "SELECT agent_role, amount_usd, ref_id FROM cost_ledger "
        " WHERE asset_id = %s ORDER BY id",
        (seed.asset_id,),
    ).fetchall()
    unmeasured = conn.execute(
        "SELECT count(*) FROM events "
        " WHERE category = 'strategy.model_cost_unmeasured'"
    ).fetchone()[0]
    total = sum(row[1] for row in ledger)

    print("\nDEGRADED-LIVE CASCADE MEASURED COST (this run, this day):")
    for role, amount, ref in ledger:
        print(f"  {role:<18} ${amount}  {ref}")
    print(f"  {'TOTAL':<18} ${total}")
    print(f"  calls the SDK did not price: {unmeasured}")
    print(f"  digest finding row: #{finding_id}")

    assert len(ledger) == expected_model_calls(1), (
        f"{len(ledger)} ledger rows for {expected_model_calls(1)} expected "
        f"calls: either a call site wrote no reservation or one made a call "
        f"the formula does not know about"
    )
    if unmeasured == 0:
        for role, amount, _ref in ledger:
            assert amount < Decimal("0.60"), (
                f"{role} is still at a reservation-shaped amount ({amount}); a "
                f"priced call reconciles below its ceiling"
            )


# ---------------------------------------------------------------------------
# 6. The null-key refusal inventory
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class NullKeyRefusal:
    """
    One governance key that ships null, and the production path that refuses.

    `phase` is which phase's work the null key gates -- recorded because two of
    the four are Phase 4's and Phase 5 inherits their consequences rather than
    owning them, and a reader deciding what to unblock first needs to know which
    is which.
    """

    getter: str
    #: What the GETTER raises. Two of the four keys have a named subclass; the
    #: other two raise the base type, and recording that difference is the point
    #: -- a caller that wants to tell "no correlation ceiling" from "no spend
    #: cap" without matching message text can only do it where a subclass exists.
    getter_raises: str
    #: The production entry point that refuses because of this key: (module,
    #: symbol). A function, not a paragraph about one.
    refuses_in: tuple[str, str]
    #: The exception an OPERATOR sees out of that entry point. Often not the
    #: getter's type: the production path wraps it so a dead letter names the
    #: subsystem that stopped rather than the config reader that raised.
    surfaces_as: tuple[str, str]
    consequence: str
    phase: str


#: Every key in `config/invariants.yaml` that is null today, and what refuses.
#:
#: This is the inventory `<success_criteria>` asks for and the 04-06 pattern
#: applied again: a deferral that nobody can find later becomes a forgetting.
#: The set below is checked AGAINST THE FILE ON DISK in both directions, so a
#: fifth null key added by a later phase with no refusal recorded here turns
#: this file red, and a key an operator finally SETS does too.
NULL_KEY_REFUSALS: dict[str, NullKeyRefusal] = {
    # REMOVED 2026-09-12 (Stage 3 reconcile): `higgsfield_credit_reserve_floor`
    # (=300), `competitor_median_min_n` (=10) and `exploration_floor` (=0.15) are
    # now SET on disk, so they are no longer null-key refusals. The cross-check
    # below reads disk in both directions, so leaving a set key here would turn
    # it red -- which is exactly how their removal was found.
    "pairwise_correlation_ceiling": NullKeyRefusal(
        getter="get_pairwise_correlation_ceiling",
        getter_raises="CorrelationCeilingNotConfigured",
        refuses_in=("strategy.correlation", "audit_calendar_correlation"),
        surfaces_as=("config.settings", "CorrelationCeilingNotConfigured"),
        consequence=(
            "The REQ-021 audit refuses rather than judging against a default. "
            "Criterion 5's 'defined ceiling' is defined nowhere; 0.3 exists "
            "only as [ASSUMED] prose. Operator action: choose a number, knowing "
            "it is a statement about tolerated attribute drift."
        ),
        phase="Phase 5",
    ),
    # --- Phase 6's learning loop (plan 06-01) -------------------------------
    #
    # Six keys in one edit, so no later plan in this phase touches config/ and
    # no number in this phase is ever defaulted in code. Every one of them
    # refuses TODAY. `evidence_thresholds` is deliberately absent from this
    # inventory: it ships `{}` rather than null, an empty dict is a legitimate
    # stored value for `get_evidence_thresholds`, and what fails closed there is
    # `get_evidence_precision(kpi)` on a MISSING ENTRY -- a different shape that
    # `_null_invariant_keys` cannot see and must not be made to.
    "pooling_shrinkage_k": NullKeyRefusal(
        getter="get_pooling_shrinkage_k",
        getter_raises="ShrinkageStrengthNotSet",
        refuses_in=("config.settings", "get_pooling_shrinkage_k"),
        surfaces_as=("config.settings", "ShrinkageStrengthNotSet"),
        consequence=(
            "Hierarchical pooling (06-03) refuses. An unset k is not k = 0, "
            "and k = 0 is the claim that no channel tells us anything about "
            "any other -- a strong statistical position arriving by default."
        ),
        phase="Phase 6",
    ),
    "step_change_freeze_cycles": NullKeyRefusal(
        getter="get_step_change_freeze_cycles",
        getter_raises="FreezeWindowNotSet",
        refuses_in=("config.settings", "get_step_change_freeze_cycles"),
        surfaces_as=("config.settings", "FreezeWindowNotSet"),
        consequence=(
            "REQ-024's freeze cannot be sized, so no step-change freeze can be "
            "written. The roadmap's criterion 7 names 'the defined window' as "
            "though one existed; it is defined nowhere. Operator action: a "
            "number of MONTHLY cycles."
        ),
        phase="Phase 6",
    ),
    "step_change_sensitivity": NullKeyRefusal(
        getter="get_step_change_sensitivity",
        getter_raises="StepChangeSensitivityNotSet",
        refuses_in=("config.settings", "get_step_change_sensitivity"),
        surfaces_as=("config.settings", "StepChangeSensitivityNotSet"),
        consequence=(
            "No drop can be classified as a platform step-change (06-05). "
            "Ships null beside the freeze window because the detection "
            "threshold is the same class of ungoverned number as the window."
        ),
        phase="Phase 6",
    ),
    "competitor_prior_weight": NullKeyRefusal(
        getter="get_competitor_prior_weight",
        getter_raises="CompetitorPriorWeightNotSet",
        refuses_in=("learning.posteriors", "seed_prior"),
        surfaces_as=("config.settings", "CompetitorPriorWeightNotSet"),
        consequence=(
            "No competitor-seeded prior can be written at all. This is the key "
            "with the sharpest failure mode in the file: a competitor prior is "
            "the shortest path from other people's audiences to a confident "
            "number about ours, which CLAUDE.md names as this project's most "
            "likely cause of death."
        ),
        phase="Phase 6",
    ),
    "account_tier_boundaries": NullKeyRefusal(
        getter="get_account_tier_boundaries",
        getter_raises="TierBoundariesNotSet",
        refuses_in=("config.settings", "get_account_tier_boundaries"),
        surfaces_as=("config.settings", "TierBoundariesNotSet"),
        consequence=(
            "REQ-020's size-comparable comparison set cannot be built. Every "
            "published nano/micro/macro follower table is unsourced marketing "
            "prose differing by an order of magnitude between sources."
        ),
        phase="Phase 6",
    ),
    "playbook_rule_threshold": NullKeyRefusal(
        getter="get_playbook_rule_threshold",
        getter_raises="PlaybookRuleThresholdNotSet",
        refuses_in=("learning.playbook", "PlaybookEntry"),
        surfaces_as=("config.settings", "PlaybookRuleThresholdNotSet"),
        consequence=(
            "`PlaybookEntry.is_a_rule_in_force` RAISES rather than answering, "
            "so no belief can act as a rule. REQ-006 says '~80%' and the tilde "
            "is why this is a key: 0.80 in code turns an approximation into a "
            "boundary later work cites as exact."
        ),
        phase="Phase 6",
    ),
    # --- Phase 7/8 keys (ADDED 2026-09-12, Stage 3 reconcile) ---------------
    #
    # These ship null today and always have; they were absent from this
    # inventory while the cross-check only covered Phases 3-6, which is exactly
    # the invisible-deferral the inventory exists to prevent. `autonomy_graduation`
    # is a nested all-null block, so `_null_invariant_keys` collapses it to the
    # parent key -- the unit an operator sets and the name its getter's refusal
    # carries. The refusal SITE for all three is the getter itself: no Phase 7/8
    # consumer is built yet, so the getter is where the refusal first bites, the
    # same shape as `account_tier_boundaries` above.
    "autonomy_graduation": NullKeyRefusal(
        getter="get_autonomy_graduation_thresholds",
        getter_raises="AutonomyGraduationThresholdsNotSet",
        refuses_in=("config.settings", "get_autonomy_graduation_thresholds"),
        surfaces_as=("config.settings", "AutonomyGraduationThresholdsNotSet"),
        consequence=(
            "No channel can graduate to unattended posting. All three sub-keys "
            "(min_cycles, pass_rate_threshold, approval_rate_threshold) are "
            "required together: a cycle count without rate floors promotes on "
            "volume alone, a rate floor without a cycle count on a lucky post."
        ),
        phase="Phase 7",
    ),
    "persona_tuning_requires_calibration": NullKeyRefusal(
        getter="get_persona_tuning_permission",
        getter_raises="PersonaTuningNotPermitted",
        refuses_in=("config.settings", "get_persona_tuning_permission"),
        surfaces_as=("config.settings", "PersonaTuningNotPermitted"),
        consequence=(
            "No sandbox persona version may change. D-53.3: until real KPIs "
            "exist, personas cannot be tuned at all, so a tuning run is refused "
            "rather than applied against nothing."
        ),
        phase="Phase 8",
    ),
    "persona_calibration_improvement_threshold": NullKeyRefusal(
        getter="get_persona_calibration_improvement_threshold",
        getter_raises="CalibrationImprovementThresholdNotSet",
        refuses_in=("config.settings", "get_persona_calibration_improvement_threshold"),
        surfaces_as=("config.settings", "CalibrationImprovementThresholdNotSet"),
        consequence=(
            "No persona change can be judged legitimate, so none is applied. "
            "D-53.3: a tuning run that cannot be measured against a bar must "
            "not take effect."
        ),
        phase="Phase 8",
    ),
}


def _null_invariant_keys() -> set[str]:
    """
    Every governance key in the invariants file that is null, read off disk.

    A nested block whose values are ALL null collapses to its PARENT key
    (e.g. `autonomy_graduation`): the operator sets such a block as one unit and
    its getter refuses naming the parent, so the inventory keys it by the parent
    too -- otherwise the dotted child `autonomy_graduation.min_cycles` would fail
    `test_each_null_keys_getter_refuses_and_names_the_key`, whose message carries
    the parent name. A PARTIALLY null block still yields dotted child keys, so a
    single forgotten sub-key is never hidden behind a set sibling. An empty dict
    (`brand_voice: {}`) is a legitimate value, not a null, and is skipped.
    """
    found: set[str] = set()

    def walk(mapping: dict, prefix: str = "") -> None:
        for key, value in mapping.items():
            if isinstance(value, dict):
                if value and all(v is None for v in value.values()):
                    found.add(f"{prefix}{key}")
                else:
                    walk(value, f"{prefix}{key}.")
            elif value is None:
                found.add(f"{prefix}{key}")

    walk(settings.load_invariants())
    return found


def test_the_inventory_lists_exactly_the_keys_that_are_null_on_disk():
    """
    Derived from the file, not transcribed from it. Both directions matter.

    A fifth null key added later with no refusal path recorded would otherwise
    ship invisibly; and an operator who SETS one of these gets a red test
    telling them the inventory, the SUMMARY's outstanding-actions list and the
    criteria that cite the key all need re-reading.

    THE EMPTY CASE IS VALID (Stage 3). When a future Stage 2/7/8 sets every
    remaining key, both sides become the empty set and this passes on
    `set() == set()` -- not vacuously: it is the assertion that nothing on disk
    is null any more, which is the real end state. The parametrized getter/path
    tests below simply collect zero cases then, because there is nothing left to
    refuse. Until then, setting any listed key turns this red on purpose, naming
    exactly which key to remove from the inventory.
    """
    assert _null_invariant_keys() == set(NULL_KEY_REFUSALS)


@pytest.mark.parametrize("key", sorted(NULL_KEY_REFUSALS))
def test_each_null_keys_getter_refuses_and_names_the_key(key):
    """
    The refusal message must name the exact invariants key.

    An operator reading a dead letter needs to know WHICH number is missing.
    `InvariantNotSet` alone does not say, and a message that says "an invariant
    is unset" sends somebody to read all four.
    """
    entry = NULL_KEY_REFUSALS[key]
    getter = getattr(settings, entry.getter)
    with pytest.raises(InvariantNotSet) as refusal:
        getter()
    assert key in str(refusal.value)
    assert type(refusal.value).__name__ == entry.getter_raises


@pytest.mark.parametrize("key", sorted(NULL_KEY_REFUSALS))
def test_each_null_keys_production_refusal_path_still_exists(key):
    """
    The named refusal site and the exception an operator sees are real symbols.

    Both, because they are usually different: two of these four getters raise
    the base `InvariantNotSet` and the production path wraps it, so an inventory
    that recorded only one of the two would send somebody grepping for a name
    that appears in neither the dead letter nor the code.
    """
    import importlib

    entry = NULL_KEY_REFUSALS[key]
    for module_name, symbol in (entry.refuses_in, entry.surfaces_as):
        assert hasattr(importlib.import_module(module_name), symbol), (
            f"{module_name}.{symbol} named for {key} does not exist"
        )
    surfaced = getattr(
        importlib.import_module(entry.surfaces_as[0]), entry.surfaces_as[1]
    )
    assert isinstance(surfaced, type) and issubclass(surfaced, Exception)
    assert entry.consequence.strip() and entry.phase.strip()


def test_the_phase_5_null_key_is_the_one_its_criteria_cite():
    """
    The inventory and the criterion map agree about which keys gate this phase.

    Two records of the same fact drift; this is the assertion that stops them.
    Reduced to ONE key on 2026-09-12 (Stage 3): exploration_floor is now set,
    so it is neither a Phase-5 null key nor a criterion dependency any more.
    Only pairwise_correlation_ceiling remains null and cited (criterion 5).
    """
    owned = {k for k, v in NULL_KEY_REFUSALS.items() if v.phase == "Phase 5"}
    cited = {
        e.depends_on_null_key
        for e in CRITERION_EVIDENCE.values()
        if e.depends_on_null_key
    }
    assert owned == cited == {"pairwise_correlation_ceiling"}


# ---------------------------------------------------------------------------
# 7. The criterion cross-check map
# ---------------------------------------------------------------------------


@dataclasses.dataclass(frozen=True)
class CriterionEvidence:
    """
    Where one ROADMAP criterion is proven, what that proof covers, and what it
    does not.

    `not_proven` is a required field with no default, deliberately. A criterion
    whose limits nobody wrote down reads as fully met to the next person, and
    "fully met" is the claim this project has already had to withdraw three
    times.
    """

    keywords: tuple[str, ...]
    tests: tuple[tuple[str, str], ...]
    symbols: tuple[tuple[str, str], ...]
    proven: str
    not_proven: str
    depends_on_null_key: str | None = None


CRITERION_EVIDENCE: dict[int, CriterionEvidence] = {
    1: CriterionEvidence(
        keywords=("cycle completes", "portfolio strategy", "populated calendar"),
        tests=(
            (
                "tests/test_strategy_cycle.py",
                "test_the_seeded_cycle_carries_constructed_findings_to_a_populated_calendar",
            ),
            (
                "tests/test_strategy_cycle.py",
                "test_live_degraded_cycle_runs_on_the_research_phase_4_can_produce_today",
            ),
            (
                "tests/test_strategy_cycle.py",
                "test_the_critique_round_is_a_stage_the_pipeline_cannot_quietly_drop",
            ),
            (
                "tests/test_strategy_stage_full.py",
                "test_a_two_channel_run_writes_one_portfolio_one_asset_and_two_channel_rows",
            ),
            (
                "tests/test_strategy_stage_full.py",
                "test_every_specialist_domain_gets_a_tactic_on_every_channel",
            ),
            (
                "tests/test_strategy_stage_full.py",
                "test_each_channel_gets_its_own_week_of_content",
            ),
            (
                "tests/test_strategy_cascade.py",
                "test_live_one_strategy_cycle_end_to_end",
            ),
        ),
        symbols=(
            ("orchestrator.stages.strategy_stage", "run_cascade"),
            ("orchestrator.stages.strategy_stage", "run_critique"),
            ("orchestrator.stages.strategy_stage", "run_tactics"),
            ("orchestrator.stages.strategy_stage", "run_calendar"),
        ),
        proven=(
            "MECHANISM, on CONSTRUCTED research findings and scripted model "
            "answers, driven through create_run/resume_run; LIVE on constructed "
            "findings by 05-01's tracer; and DEGRADED-LIVE on real models over "
            "the only research Phase 4 can produce today -- three real trend "
            "rows and one real digest whose competitor, pattern and "
            "own-performance sections are empty and say why."
        ),
        not_proven=(
            "TWO gaps remain -- both now 'a cycle has not RUN', not 'a key is "
            "null'. The Stage 3 reconcile (2026-09-12) removed the null-key "
            "blockers; it did not run the cycle that would clear these. "
            "(1) A cycle on HEALTHY real research. competitor_median_min_n is "
            "now set (10), so outlier scoring no longer refuses on that key -- "
            "but the REQ-017 canary is still unreachable and scraping still "
            "needs an unpurchased residential proxy (04-VERIFICATION), so "
            "healthy real research cannot be produced yet. The degraded-live "
            "leg is still the closest thing that exists. "
            "(2) THE FINAL CLAUSE -- 'to a populated calendar with content "
            "items'. exploration_floor is now set (0.15), so "
            "resolve_exploration_floor() no longer raises -- but every cycle "
            "proof STILL supplies the floor via a patch rather than reading the "
            "set invariant. What is unproven is that a real cycle has been "
            "driven end to end through the production resolver with no patch -- "
            "that is Stage 5.2, and it has not run. Operator action: one cycle, "
            "no monkeypatch, on the invariant path."
        ),
        depends_on_null_key=None,
    ),
    2: CriterionEvidence(
        keywords=("narrative", "schema validation", "not by review"),
        tests=(
            (
                "tests/test_hypotheses.py",
                "test_a_strategy_that_is_only_narrative_with_an_empty_list_is_rejected",
            ),
            (
                "tests/test_hypotheses.py",
                "test_the_non_finite_refusal_is_explicit_and_not_incidental",
            ),
            (
                "tests/test_strategy_cascade.py",
                "test_a_narrative_only_answer_dead_letters_the_cascade_stage",
            ),
            (
                "tests/test_strategy_cycle.py",
                "test_a_narrative_only_cmo_answer_leaves_every_table_empty",
            ),
        ),
        symbols=(
            ("agents.hypotheses", "StrategyOutput"),
            ("agents.hypotheses", "Hypothesis"),
            ("agents.hypotheses", "KPI_VOCABULARY"),
        ),
        proven=(
            "Three separate claims: the object cannot be CONSTRUCTED, the caller "
            "cannot obtain an unvalidated one, and the refusal holds in the live "
            "path -- each tested apart. Fully met."
        ),
        not_proven=(
            "Nothing outstanding. The gate is mechanical, and a live model has "
            "cleared it (05-01) as well as failed it on purpose."
        ),
    ),
    3: CriterionEvidence(
        keywords=("is_exploration", "15", "25", "bandit", "confidence"),
        tests=(
            (
                "tests/test_calendar_allocator.py",
                "test_the_exploration_share_stays_in_req_012s_band",
            ),
            (
                "tests/test_calendar_allocator.py",
                "test_the_quota_is_fixed_before_the_bandit_is_ever_consulted",
            ),
            (
                "tests/test_calendar_allocator.py",
                "test_a_confident_bandit_moves_which_combination_explores_not_how_many",
            ),
            (
                "tests/test_strategy_cycle.py",
                "test_the_cycles_exploration_quota_is_the_one_the_calendar_stage_recorded",
            ),
            (
                "tests/test_strategy_cycle.py",
                "test_the_calendar_stage_refuses_while_the_exploration_floor_is_null",
            ),
        ),
        symbols=(
            ("strategy.allocator", "allocate_exploration_slots"),
            ("strategy.allocator", "exploration_slot_indices"),
            ("strategy.allocator", "EXPLORATION_FLOOR_BAND"),
            ("orchestrator.stages.strategy_stage", "resolve_exploration_floor"),
        ),
        proven=(
            "The quota is fixed before confidence is consulted -- proven by a "
            "pure-reorder mutation with byte-identical output that went red on "
            "the ORDER assertion alone -- and the share is at or above the "
            "floor at every legal weekly volume, under an EXPLICITLY SUPPLIED "
            "floor."
        ),
        not_proven=(
            "TWO things, and neither is a coverage gap. "
            "(1) REQ-012 IN FORCE. exploration_floor is now set (0.15), so the "
            "production resolver no longer refuses -- but every cycle proof "
            "STILL supplies the floor via a patch rather than reading the set "
            "invariant. What is unproven is that a real cycle has built a "
            "calendar on the invariant path with no patch -- setting the key "
            "removed the blocker, it did not run the cycle (Stage 5.2). "
            "(2) THE BAND AS THIS CRITERION WORDS IT. 'Within the 15-25% band' "
            "reads as a claim about the resulting SHARE; the code enforces it "
            "on the input FLOOR. Measured across the whole legal input space, "
            "26 of 63 (slots x floor) combinations put the share above 25% -- "
            "six posts a week at floor 0.20 is 33.3%. That is arithmetic, not "
            "a defect: at 1, 2, 3 and 7 slots NO integer count lands inside the "
            "band at all, and where one does at a small volume it is below the "
            "operator's floor, which REQ-012 forbids. So the ruling is that the "
            "band bounds the floor, the share is recorded per week rather than "
            "clamped, and THIS CRITERION'S WORDING is what needs amending. That "
            "amendment is the owner's and has not been made."
        ),
        depends_on_null_key=None,
    ),
    4: CriterionEvidence(
        keywords=("content_attributes", "before publish", "refused"),
        tests=(
            (
                "tests/test_attributes_before_publish.py",
                "test_an_item_with_no_attributes_row_is_refused",
            ),
            (
                "tests/test_attributes_before_publish.py",
                "test_the_publish_path_refuses_before_the_connector_is_reached",
            ),
            (
                "tests/test_attributes_before_publish.py",
                "test_the_orchestrator_calls_the_check_from_exactly_one_place",
            ),
            (
                "tests/test_strategy_cycle.py",
                "test_every_content_item_the_cycle_wrote_has_its_attributes_row",
            ),
        ),
        symbols=(
            ("publish.guard", "enforce_attributes_present"),
            ("publish.guard", "AttributesNotSet"),
        ),
        proven=(
            "Both halves: the producer writes the attributes row in the content "
            "item's own transaction, and the publish path refuses an item "
            "without one before any connector is reached. Fully met."
        ),
        not_proven=(
            "Nothing outstanding for the rule itself. Note only that no item "
            "planned by the cascade has yet been published -- the guard is "
            "proven on seeded publications, not on a calendar-to-platform run."
        ),
    ),
    5: CriterionEvidence(
        keywords=("Pairwise", "quarter", "ceiling", "decorrelated"),
        tests=(
            (
                "tests/test_correlation_audit.py",
                "test_a_quarter_from_the_allocator_passes_under_an_explicit_ceiling",
            ),
            (
                "tests/test_correlation_audit.py",
                "test_a_collapsed_calendar_fails_the_same_audit_and_names_the_pair",
            ),
            (
                "tests/test_correlation_audit.py",
                "test_the_audit_refuses_when_no_ceiling_is_supplied",
            ),
            (
                "tests/test_correlation_audit.py",
                "test_a_quarter_that_straddles_a_design_cycle_measures_worse",
            ),
            (
                "tests/test_strategy_cycle.py",
                "test_the_cycles_own_quarter_passes_a_supplied_ceiling_and_refuses_without_one",
            ),
        ),
        symbols=(
            ("strategy.correlation", "audit_calendar_correlation"),
            ("strategy.correlation", "cramers_v"),
            ("strategy.allocator", "assign_attribute_combinations"),
        ),
        proven=(
            "An aligned quarter of the production design measures 0.03-0.07 "
            "worst-pair Cramer's V, a deliberately collapsed quarter measures "
            "1.0 and the audit names the offending pair, and the audit refuses "
            "rather than defaulting when no ceiling is supplied."
        ),
        not_proven=(
            "TWO, now that WR-06 is closed. "
            "(1) THE CEILING ITSELF. pairwise_correlation_ceiling is null and "
            "0.3 exists only as [ASSUMED] prose. 'Below the defined ceiling' "
            "cannot be true while no ceiling is defined. A window straddling a "
            "design cycle boundary measures 0.244 -- under 0.3, but not by "
            "much, so the number an operator picks is a real decision about "
            "tolerated drift. "
            "(2) A PRODUCTION CALLER. audit_calendar_correlation has zero: no "
            "stage invokes it, so nothing it measures reaches "
            "pipeline_stages.output_json and the control cannot fire. "
            "REQUIREMENTS.md said '05-04 wires it'; 05-04 did not, and that "
            "sentence is withdrawn. No phase currently owns the wiring. "
            "WR-06 -- the pooled window and the underived levels, which would "
            "have made the audit answer the wrong question even with a ceiling "
            "and a caller -- IS closed: the window is scoped to one channel "
            "through its tactic's strategy and the channel's own vocabulary is "
            "a required argument."
        ),
        depends_on_null_key="pairwise_correlation_ceiling",
    ),
    6: CriterionEvidence(
        keywords=("Growth", "agent_scorecards", "post_scores"),
        tests=(
            (
                "tests/test_scorecard_writer.py",
                "test_only_one_production_module_writes_the_guarded_tables",
            ),
            (
                "tests/test_scorecard_writer.py",
                "test_growth_grading_growth_is_refused_by_the_most_privileged_caller",
            ),
            (
                "tests/test_scorecard_writer.py",
                "test_a_non_growth_scored_by_is_refused",
            ),
            (
                "tests/test_scorecard_writer.py",
                "test_a_non_growth_role_cannot_write_a_post_score",
            ),
            (
                "tests/test_strategy_cycle.py",
                "test_only_growth_may_write_a_scorecard_for_the_agents_this_cycle_ran",
            ),
        ),
        symbols=(
            ("learning.scorecards", "write_scorecard"),
            ("learning.scorecards", "write_post_score"),
            ("learning.scorecards", "NotTheScoringRole"),
            ("learning.scorecards", "SelfAssessmentRefused"),
        ),
        proven=(
            "A single-writer chokepoint enforced by an AST scan with "
            "demonstrated teeth, plus the row-keyed self-grading refusal, plus "
            "the same boundary drawn one level up in the roster (the authors do "
            "not review their own draft). Fully met."
        ),
        not_proven=(
            "Growth has no external grader. Nothing in this system oversees the "
            "overseer, and learning/scorecards.py says so in the refusal rather "
            "than providing a bypass."
        ),
    ),
}


#: Every file that patches the production exploration-floor refusal, and how
#: many times. A LITERAL, so a new patch site has to be added here deliberately
#: and a removed one has to be noticed.
#:
#: 05-VERIFICATION named four sites. There are eleven, in three files -- so the
#: finding was understated rather than overstated, and counting them is the only
#: way anybody would know.
EXPLORATION_FLOOR_PATCH_SITES: dict[str, int] = {
    # 8, not the 7 this literal long said: an eighth site landed in the
    # format-lanes work (the lane-derivation calendar tests) without this
    # census being re-counted, so the census itself was red on main --
    # exactly the conversation it exists to force, had anyone run it.
    # Re-counted 2026-09-11 while adding the weekly-tick site below.
    "tests/test_strategy_cascade.py": 8,
    "tests/test_strategy_cycle.py": 3,
    "tests/test_strategy_stage_full.py": 1,
    # The weekly calendar tick (Phase 6 loop-closure work, 2026-09-11): one
    # fixture supplying the floor to `run_weekly_calendar_tick`, which resolves
    # it through the SAME production seam `run_calendar` does.
    "tests/test_weekly_calendar.py": 1,
}


def _floor_patch_lines(relative_path: str) -> list[int]:
    """Line numbers where this file patches `resolve_exploration_floor` out."""
    tree = ast.parse((REPO_ROOT / relative_path).read_text(encoding="utf-8"))
    return sorted(
        node.lineno
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "setattr"
        and len(node.args) >= 2
        and isinstance(node.args[1], ast.Constant)
        and node.args[1].value == "resolve_exploration_floor"
    )


def test_every_cycle_proof_still_supplies_the_floor_rather_than_reading_the_invariant():
    """
    The collective fact, made checkable instead of merely written down.

    Each patch site's own docstring is honest and none of them can see the
    others, so the sentence that matters -- every proof of the calendar leg runs
    on a patched path, including both LIVE ones -- was true and recorded
    nowhere. This test is where it lives:

      * it COUNTS the sites across the whole suite, against a literal, so a new
        one is a deliberate edit here and a removed one is noticed;
      * it requires every file that patches to carry the marker, so a reader who
        arrives at any one of them is told what the other ones mean;
      * it asserts the resolver is still the FIRST thing run_calendar does, so
        the floor a real cycle would read is read before any other work.

    UPDATED 2026-09-12 (Stage 3): `exploration_floor` is now SET (0.15), so the
    two assertions that required it to be NULL -- the resolver raising, and the
    on-disk value being None -- are gone; they were this test's only red lines
    on `main` once the key was set. What remains is the claim that still holds:
    every proof SUPPLIES the floor via a patch rather than reading the set
    invariant, so criteria 1 and 3 stay not-proven until an unpatched cycle runs
    (Stage 5.2). When it does, the patches come out and this test retires.
    """
    found = {
        path: _floor_patch_lines(path)
        for path in sorted(
            str(p.relative_to(REPO_ROOT)).replace("\\", "/")
            for p in (REPO_ROOT / "tests").glob("test_*.py")
        )
    }
    patching = {path: len(lines) for path, lines in found.items() if lines}
    assert patching == EXPLORATION_FLOOR_PATCH_SITES, (
        f"the set of tests that patch out `resolve_exploration_floor` changed: "
        f"{patching}. If a patch was REMOVED because a real unpatched cycle now "
        f"covers it, CRITERION_EVIDENCE[1] and [3] and "
        f"CALENDAR_PROVEN_ONLY_UNDER_A_PATCHED_REFUSAL all describe a gap that "
        f"is closing and must be rewritten, not merely re-counted."
    )
    assert sum(patching.values()) == 13

    for path in patching:
        source = (REPO_ROOT / path).read_text(encoding="utf-8")
        assert CALENDAR_PROVEN_ONLY_UNDER_A_PATCHED_REFUSAL in source, (
            f"{path} patches the production calendar floor without carrying "
            f"the collective statement, so a reader of that file alone cannot "
            f"tell that every other proof does the same"
        )

    # The resolver is the FIRST thing run_calendar does, so the floor is read
    # before any part of the stage runs. Unchanged by the key being set: this
    # is a structural claim about the production path, not about the value.
    body = ast.parse(
        pathlib.Path(strategy_stage.__file__).read_text(encoding="utf-8")
    )
    run_calendar = next(
        node
        for node in body.body
        if isinstance(node, ast.FunctionDef) and node.name == "run_calendar"
    )
    statements = [
        ast.unparse(node)
        for node in run_calendar.body
        if not (
            isinstance(node, ast.Expr) and isinstance(node.value, ast.Constant)
        )
    ]
    assert any("resolve_exploration_floor()" in line for line in statements[:3]), (
        f"the floor is no longer resolved at the top of run_calendar: "
        f"{statements[:3]}"
    )

    # The key IS set now -- the production resolver returns a value rather than
    # refusing. That is the new precondition for this whole apparatus: it does
    # not prove a cycle ran, only that the structural blocker is gone.
    assert settings.load_invariants()["exploration_floor"] is not None, (
        "exploration_floor is null again. If that is deliberate, this test and "
        "CRITERION_EVIDENCE[1]/[3] revert to their pre-Stage-3 null-key wording."
    )


def _roadmap_criteria() -> dict[int, str]:
    """
    Phase 5's numbered success criteria, parsed off ROADMAP.md.

    Parsed rather than transcribed. A transcribed copy of a requirement is a
    second reading of it that drifts silently; this one goes red the moment the
    roadmap says something different.
    """
    text = (REPO_ROOT / ".planning" / "ROADMAP.md").read_text(encoding="utf-8")
    start = text.index("### Phase 5: Agent team and strategy cascade")
    section = text[start : text.index("Scope detail", start)]
    body = section[section.index("**Success Criteria**") :]

    criteria: dict[int, str] = {}
    current: int | None = None
    buffer: list[str] = []
    for line in body.splitlines()[1:]:
        match = re.match(r"^\s{2,}(\d+)\.\s+(.*)$", line)
        if match:
            if current is not None:
                criteria[current] = " ".join(buffer)
            current = int(match.group(1))
            buffer = [match.group(2).strip()]
        elif current is not None and line.strip():
            buffer.append(line.strip())
    if current is not None:
        criteria[current] = " ".join(buffer)
    return criteria


def _test_names(relative_path: str) -> set[str]:
    """Every top-level function name defined in a test file, via AST."""
    source = (REPO_ROOT / relative_path).read_text(encoding="utf-8")
    tree = ast.parse(source)
    return {
        node.name
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
    }


def _missing_evidence(evidence: CriterionEvidence) -> list[str]:
    """Which named tests and symbols are absent. Empty means all present."""
    import importlib

    missing: list[str] = []
    by_file: dict[str, set[str]] = {}
    for path, name in evidence.tests:
        if path not in by_file:
            by_file[path] = _test_names(path)
        if name not in by_file[path]:
            missing.append(f"{path}::{name}")
    for module_name, symbol in evidence.symbols:
        module = importlib.import_module(module_name)
        if not hasattr(module, symbol):
            missing.append(f"{module_name}.{symbol}")
    return missing


def test_the_map_covers_exactly_the_criteria_the_roadmap_states():
    """
    Six criteria in the roadmap, six in the map, same numbers.

    A criterion added upstream with no entry here would otherwise be invisible
    at the gate -- the map would still pass, and would still read as complete.
    """
    roadmap = _roadmap_criteria()
    assert set(roadmap) == set(CRITERION_EVIDENCE) == {1, 2, 3, 4, 5, 6}
    assert all(text.strip() for text in roadmap.values())


@pytest.mark.parametrize("number", sorted(CRITERION_EVIDENCE))
def test_each_criterions_entry_still_describes_the_criterion_the_roadmap_states(
    number,
):
    """The entry is bound to the roadmap's own wording, not to a paraphrase."""
    roadmap_text = _roadmap_criteria()[number].lower()
    evidence = CRITERION_EVIDENCE[number]
    absent = [k for k in evidence.keywords if k.lower() not in roadmap_text]
    assert absent == [], (
        f"criterion {number}'s entry keys off {absent}, which the roadmap no "
        f"longer says: {roadmap_text!r}"
    )


@pytest.mark.parametrize("number", sorted(CRITERION_EVIDENCE))
def test_every_criterions_named_evidence_exists(number):
    """
    A refactor that deletes a proof breaks the gate loudly rather than quietly.

    This is the whole point of the map: `/gsd:verify-work` reads one file to
    find where each criterion is proven, and that only stays true if the file
    cannot go stale in silence.
    """
    evidence = CRITERION_EVIDENCE[number]
    assert _missing_evidence(evidence) == []
    assert evidence.tests and evidence.symbols
    assert evidence.proven.strip() and evidence.not_proven.strip()


def test_the_evidence_checker_reports_a_name_that_does_not_exist():
    """Non-vacuity. A checker that never fails is not checking."""
    fabricated = dataclasses.replace(
        CRITERION_EVIDENCE[1],
        tests=(("tests/test_strategy_cycle.py", "test_no_such_proof_was_ever_written"),),
        symbols=(("strategy.allocator", "no_such_symbol"),),
    )
    assert sorted(_missing_evidence(fabricated)) == [
        "strategy.allocator.no_such_symbol",
        "tests/test_strategy_cycle.py::test_no_such_proof_was_ever_written",
    ]


@pytest.mark.parametrize(
    "number",
    sorted(n for n, e in CRITERION_EVIDENCE.items() if e.depends_on_null_key),
)
def test_a_criterion_gated_on_a_null_key_names_it_and_the_key_is_still_null(number):
    """
    The deferral cannot become forgetting, in either direction.

    If the key is still null, the entry has to name it -- so the limitation
    travels with the evidence. If an operator SETS the key, this test goes red,
    because the entry's `not_proven` text has just become false and somebody has
    to re-read it rather than inherit a stale caveat that now understates what
    the system can do.
    """
    evidence = CRITERION_EVIDENCE[number]
    key = evidence.depends_on_null_key
    assert key is not None
    assert key in evidence.not_proven, (
        f"criterion {number} is gated on {key!r} but its entry does not say so"
    )
    assert settings.load_invariants()[key] is None, (
        f"{key} has been SET. Criterion {number}'s entry still says it is null; "
        f"re-read `not_proven` before this reads as an unmet gap it no longer is"
    )


# ---------------------------------------------------------------------------
# Task-3 regression: the calendar reads the strategy IN FORCE
# ---------------------------------------------------------------------------


def test_the_calendar_prefers_the_active_channel_strategy_over_this_runs_draft(
    clean_b5_tables, monkeypatch
):
    """
    The fix that makes promotion mean something, proven through the REAL
    state machine: an ACTIVE channel strategy (3 posts/week, with its own
    copywriter tactic) exists before the monthly run; the run's fresh SMM
    draft asks for 10; the calendar sizes the week from the ACTIVE one --
    because a promoted strategy that did not change what gets planned would
    be a label, which is exactly what it used to be.

    The BOOTSTRAP path (no active strategy -> the run's own draft governs) is
    the standing behaviour every other cycle test in this file exercises, so
    this test only has to prove the preference.
    """
    from agents.hypotheses import ChannelStrategyOutput
    from strategy import insert_strategy

    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)

    active = insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        level="channel",
        output=ChannelStrategyOutput.model_validate(channel_payload(3)),
        created_by_agent="smm",
        evidence_refs=[1],
    )
    conn.execute(
        "UPDATE strategies SET status = 'active' WHERE id = %s", (active.id,)
    )
    conn.execute(
        "INSERT INTO tactics (strategy_id, owner_agent, target_kpi, "
        "mechanism, eval_window_days, status) "
        "VALUES (%s, 'copywriter', 'percentile_rank', 'incumbent tactic', "
        "30, 'draft')",
        (active.id,),
    )

    query = wire(
        monkeypatch, scripted_cycle(1, approving=True, cited=seed.finding_ids)
    )
    run_id = create_run(conn, seed.asset_id, PIPELINE_TYPE, STAGE_NAMES)
    assert resume_run(conn, run_id) == "completed"

    calendar = stage_row(conn, run_id, STAGE_CALENDAR)["output"]
    record = calendar["by_channel"][str(seed.channel_id)]
    assert record["strategy_id"] == active.id
    assert record["strategy_status"] == "active"
    assert record["slots"] == 3
    assert record["cascade_posts_per_week"] == 3, (
        "the governing strategy's own number, not the fresh draft's 10"
    )

    items = conn.execute(
        "SELECT count(*) FROM content_items WHERE asset_id = %s",
        (seed.asset_id,),
    ).fetchone()[0]
    assert items == 3

    # And the fresh draft, which lost nothing but governs nothing, was
    # offered to the challenger door in the same run: same predicate as the
    # incumbent here, so it is refused as no experiment -- recorded by name.
    critique = stage_row(conn, run_id, STAGE_CRITIQUE)["output"]
    draft_id = stage_row(conn, run_id, STAGE_CASCADE)["output"][
        "channel_strategy_ids"
    ][str(seed.channel_id)]
    assert (
        critique["challenger_refusals"][str(draft_id)].split(":")[0]
        == "same_attributes_as_incumbent"
    )


def test_a_run_with_a_differing_draft_designates_it_the_channels_challenger(
    clean_b5_tables, monkeypatch
):
    """
    The actuator, end to end through the state machine: with an ACTIVE
    incumbent claiming a DIFFERENT attribute combination, the monthly run's
    approved channel draft leaves the cycle as `status='challenger'` -- the
    row `run_promotion` walks on the 8th, which no production path could
    ever produce before this session.
    """
    from agents.hypotheses import ChannelStrategyOutput
    from strategy import insert_strategy

    conn = clean_b5_tables
    seed = seed_strategy_inputs(conn)

    incumbent_payload = channel_payload(3)
    incumbent_payload["constraints"]["content_attributes"] = {
        "hook_type": "statement"
    }
    incumbent = insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        level="channel",
        output=ChannelStrategyOutput.model_validate(incumbent_payload),
        created_by_agent="smm",
        evidence_refs=[1],
    )
    conn.execute(
        "UPDATE strategies SET status = 'active' WHERE id = %s",
        (incumbent.id,),
    )
    conn.execute(
        "INSERT INTO tactics (strategy_id, owner_agent, target_kpi, "
        "mechanism, eval_window_days, status) "
        "VALUES (%s, 'copywriter', 'percentile_rank', 'incumbent tactic', "
        "30, 'draft')",
        (incumbent.id,),
    )

    wire(monkeypatch, scripted_cycle(1, approving=True, cited=seed.finding_ids))
    run_id = create_run(conn, seed.asset_id, PIPELINE_TYPE, STAGE_NAMES)
    assert resume_run(conn, run_id) == "completed"

    critique = stage_row(conn, run_id, STAGE_CRITIQUE)["output"]
    draft_id = stage_row(conn, run_id, STAGE_CASCADE)["output"][
        "channel_strategy_ids"
    ][str(seed.channel_id)]
    assert critique["challengers"] == {str(draft_id): "designated"}

    status, refs = conn.execute(
        "SELECT status, evidence_refs FROM strategies WHERE id = %s",
        (draft_id,),
    ).fetchone()
    assert status == "challenger"
    assert sorted(int(x) for x in refs) == sorted(seed.finding_ids), (
        "the challenger carries the portfolio's cited research, so the "
        "promotion gate's no_evidence clause cannot orphan it"
    )
