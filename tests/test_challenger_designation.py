"""
The draft -> challenger door: the actuator the promotion gate was waiting for.

EVERY ROW HERE IS CONSTRUCTED. No strategy has ever been designated a
challenger in production -- that is the point: until `strategy/challenger.py`
existed, NOTHING in production wrote `status='challenger'` at all, so
`run_promotion` walked an empty set forever. These tests prove the door's
refusal vocabulary, its CAS discipline, its evidence propagation, and the
producer -> consumer predicate flow (Phase 6.1 criteria 1 and 2) against rows
this file builds.
"""

from __future__ import annotations

import datetime as dt
import json
from typing import Any

import pytest

from agents.hypotheses import ChannelStrategyOutput, StrategyOutput
from orchestrator.stages import learning_stage
from strategy import insert_strategy
from strategy.challenger import (
    MAX_ACTIVE_CHALLENGERS_PER_CHANNEL,
    ChallengerRefused,
    designate_challenger,
)
from tests.seeded_strategy import (
    channel_payload,
    portfolio_payload,
    seed_strategy_inputs,
)

NOW = dt.datetime(2026, 9, 10, 12, 0, tzinfo=dt.timezone.utc)


# ---------------------------------------------------------------------------
# Construction helpers
# ---------------------------------------------------------------------------


def build_lineage(
    conn,
    *,
    cited: tuple[int, ...] = (1,),
    incumbent_attributes: dict[str, str] | None = None,
    activate_incumbent: bool = True,
):
    """
    Portfolio -> asset -> channel(draft) plus, optionally, an ACTIVE channel
    incumbent -- the exact shape a monthly cascade leaves behind when a
    previous month's strategy is in force.
    """
    seed = seed_strategy_inputs(conn, with_findings=False)

    portfolio = insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=None,
        level="portfolio",
        output=StrategyOutput.model_validate(portfolio_payload(cited)),
        created_by_agent="cmo",
        evidence_refs=list(cited),
    )
    asset_row = insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=None,
        level="asset",
        output=StrategyOutput.model_validate(portfolio_payload()),
        created_by_agent="smm",
        parent_version_id=portfolio.id,
    )

    incumbent = None
    if activate_incumbent:
        payload = channel_payload()
        if incumbent_attributes is not None:
            payload["constraints"]["content_attributes"] = incumbent_attributes
        incumbent = insert_strategy(
            conn,
            asset_id=seed.asset_id,
            channel_id=seed.channel_id,
            level="channel",
            output=ChannelStrategyOutput.model_validate(payload),
            created_by_agent="smm",
            parent_version_id=asset_row.id,
            evidence_refs=list(cited),
        )
        conn.execute(
            "UPDATE strategies SET status = 'active' WHERE id = %s",
            (incumbent.id,),
        )

    draft_payload = channel_payload()
    draft_payload["constraints"]["content_attributes"] = {"hook_type": "stat"}
    draft = insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        level="channel",
        output=ChannelStrategyOutput.model_validate(draft_payload),
        created_by_agent="smm",
        parent_version_id=asset_row.id,
    )
    return seed, portfolio, incumbent, draft


def status_of(conn, strategy_id: int) -> str:
    return conn.execute(
        "SELECT status FROM strategies WHERE id = %s", (strategy_id,)
    ).fetchone()[0]


# ---------------------------------------------------------------------------
# 1. The happy path, and what it writes
# ---------------------------------------------------------------------------


def test_a_qualifying_draft_becomes_the_channels_challenger(clean_b5_tables):
    """
    Incumbent active, predicate differs, research cited -> designated, with
    the portfolio's evidence_refs propagated onto the row (a challenger with
    none could never clear `promote_challenger`'s no_evidence gate).
    """
    conn = clean_b5_tables
    seed, portfolio, incumbent, draft = build_lineage(conn, cited=(1, 2))

    assert designate_challenger(conn, strategy_id=draft.id) == "designated"
    assert status_of(conn, draft.id) == "challenger"
    refs = conn.execute(
        "SELECT evidence_refs FROM strategies WHERE id = %s", (draft.id,)
    ).fetchone()[0]
    assert sorted(int(x) for x in refs) == [1, 2]
    # The incumbent is untouched: designation proposes, promotion decides.
    assert status_of(conn, incumbent.id) == "active"


def test_designation_is_idempotent_for_a_re_driven_resume(clean_b5_tables):
    conn = clean_b5_tables
    _, _, _, draft = build_lineage(conn)
    assert designate_challenger(conn, strategy_id=draft.id) == "designated"
    assert designate_challenger(conn, strategy_id=draft.id) == "already_challenger"


def test_the_designation_event_records_the_attributes_honest_scope(
    clean_b5_tables,
):
    """
    ROADMAP Phase 6.1's own framing, recorded where the claim is made: any
    later promotion is evidence about the ATTRIBUTES (exploration-slot posts
    under the incumbent), never about this strategy's execution.
    """
    conn = clean_b5_tables
    _, _, _, draft = build_lineage(conn)
    designate_challenger(conn, strategy_id=draft.id)
    detail = conn.execute(
        "SELECT detail FROM events "
        " WHERE category = 'strategy.challenger_designated' "
        " ORDER BY id DESC LIMIT 1"
    ).fetchone()[0]
    assert detail["strategy_id"] == draft.id
    assert detail["content_attributes"] == {"hook_type": "stat"}
    assert "about the attributes" in detail["evidence_meaning"]


# ---------------------------------------------------------------------------
# 2. The refusal vocabulary -- every clause of the experiment design
# ---------------------------------------------------------------------------


def refusal(conn, strategy_id: int) -> ChallengerRefused:
    with pytest.raises(ChallengerRefused) as caught:
        designate_challenger(conn, strategy_id=strategy_id)
    return caught.value


def test_no_incumbent_refuses_and_points_at_the_bootstrap_door(clean_b5_tables):
    conn = clean_b5_tables
    _, _, _, draft = build_lineage(conn, activate_incumbent=False)
    exc = refusal(conn, draft.id)
    assert exc.reason == "no_incumbent"
    assert status_of(conn, draft.id) == "draft"


def test_a_predicate_identical_to_the_incumbents_proposes_no_experiment(
    clean_b5_tables,
):
    conn = clean_b5_tables
    _, _, _, draft = build_lineage(
        conn, incumbent_attributes={"hook_type": "stat"}
    )
    exc = refusal(conn, draft.id)
    assert exc.reason == "same_attributes_as_incumbent"


def test_a_draft_with_no_predicate_is_refused_at_designation(clean_b5_tables):
    """
    Criterion 3's forward half: a predicate-less strategy is refused, not
    defaulted -- HERE, in the month that produced it, rather than only at the
    promotion gate months later (where `no_attribute_predicate` still stands
    as the second line of defence).
    """
    conn = clean_b5_tables
    seed, _, _, draft = build_lineage(conn)
    # Simulate a pre-Phase-6.1 draft by stripping the predicate off the row.
    conn.execute(
        "UPDATE strategies SET constraints_json = constraints_json - "
        "'content_attributes' WHERE id = %s",
        (draft.id,),
    )
    exc = refusal(conn, draft.id)
    assert exc.reason == "no_attribute_predicate"


def test_an_uncited_lineage_is_refused_rather_than_queued_to_fail_monthly(
    clean_b5_tables,
):
    conn = clean_b5_tables
    _, portfolio, _, draft = build_lineage(conn)
    conn.execute(
        "UPDATE strategies SET evidence_refs = '[]'::jsonb WHERE id = %s",
        (portfolio.id,),
    )
    exc = refusal(conn, draft.id)
    assert exc.reason == "no_evidence"


def test_non_channel_levels_and_non_drafts_have_no_challenger_path(
    clean_b5_tables,
):
    conn = clean_b5_tables
    _, portfolio, incumbent, draft = build_lineage(conn)
    assert refusal(conn, portfolio.id).reason == "not_channel_level"
    assert refusal(conn, incumbent.id).reason == "not_a_draft"


def test_the_standing_bound_refuses_a_fourth_proposal_by_name(clean_b5_tables):
    conn = clean_b5_tables
    seed, portfolio, incumbent, draft = build_lineage(conn)
    # Fill the channel to the bound with constructed challengers.
    for n in range(MAX_ACTIVE_CHALLENGERS_PER_CHANNEL):
        conn.execute(
            "INSERT INTO strategies "
            "(asset_id, channel_id, level, version, constraints_json, "
            " hypotheses_json, status, created_by_agent, evidence_refs) "
            "VALUES (%s, %s, 'channel', %s, %s, '[]', 'challenger', 'smm', "
            "'[1]')",
            (
                seed.asset_id,
                seed.channel_id,
                100 + n,
                json.dumps({"content_attributes": {"hook_type": f"h{n}"}}),
            ),
        )
    exc = refusal(conn, draft.id)
    assert exc.reason == "challenger_bound_reached"
    assert status_of(conn, draft.id) == "draft"


def test_a_lost_race_is_refused_and_leaves_no_event(clean_b5_tables):
    """
    UF-2's discipline on the third door: the CAS rowcount is checked BEFORE
    the event, so a row flipped between the read and the write refuses
    rather than reporting a designation that did not happen.
    """
    conn = clean_b5_tables
    _, _, _, draft = build_lineage(conn)

    class FlippingConn:
        def __init__(self, real):
            self._real = real
            self._armed = True

        def execute(self, sql, params=None):
            if self._armed and "SET status = 'challenger'" in sql:
                # Another writer got there first, exactly between our read
                # and our write.
                self._armed = False
                self._real.execute(
                    "UPDATE strategies SET status = 'superseded' "
                    "WHERE id = %s",
                    (params[1],),
                )
            return self._real.execute(sql, params)

    exc_conn = FlippingConn(conn)
    with pytest.raises(ChallengerRefused) as caught:
        designate_challenger(exc_conn, strategy_id=draft.id)
    assert caught.value.reason == "lost_race"
    count = conn.execute(
        "SELECT count(*) FROM events "
        " WHERE category = 'strategy.challenger_designated'"
    ).fetchone()[0]
    assert count == 0


def test_pre_existing_drafts_keep_their_recorded_disposition(clean_b5_tables):
    """
    Criterion 3's other half: designation is offered to specific ids by the
    stage that produced them, never swept over history -- an old draft that
    was refused with `active_exists`/`not_reviewed` in its own run's output
    stays exactly as its run recorded it.
    """
    conn = clean_b5_tables
    seed, portfolio, incumbent, draft = build_lineage(conn)
    old_draft_id = conn.execute(
        "INSERT INTO strategies "
        "(asset_id, channel_id, level, version, constraints_json, "
        " hypotheses_json, status, created_by_agent, evidence_refs) "
        "VALUES (%s, %s, 'channel', 50, '{}', '[]', 'draft', 'smm', '[]') "
        "RETURNING id",
        (seed.asset_id, seed.channel_id),
    ).fetchone()[0]

    designate_challenger(conn, strategy_id=draft.id)
    assert status_of(conn, int(old_draft_id)) == "draft"


# ---------------------------------------------------------------------------
# 3. Producer -> consumer: the predicate a cascade-shaped row carries is the
#    predicate the promotion gate filters by (criteria 1 and 2)
# ---------------------------------------------------------------------------


def test_the_designated_challengers_predicate_filters_the_promotion_holdout(
    clean_b5_tables,
):
    """
    End to end across the seam, on constructed rows: a cascade-SHAPED channel
    strategy (validated by `ChannelStrategyOutput`, persisted by
    `insert_strategy`, designated by the one challenger door) carries a
    predicate `_attribute_predicate` accepts, and `_temporal_split` selects
    by it -- the challenger's exploration-slot posts land in the holdout, and
    an INCUMBENT-attribute predicate selects NONE of them (the non-vacuity
    half: a predicate that cannot exclude filters nothing).
    """
    conn = clean_b5_tables
    seed, portfolio, incumbent, draft = build_lineage(conn)
    designate_challenger(conn, strategy_id=draft.id)

    row = conn.execute(
        "SELECT constraints_json, created_at FROM strategies WHERE id = %s",
        (draft.id,),
    ).fetchone()
    predicate = learning_stage._attribute_predicate(row[0])
    assert predicate == {"hook_type": "stat"}

    # Constructed scored posts either side of the challenger's birth: two
    # matured BEFORE (motivating, incumbent-hooked), two after carrying the
    # challenger's combination, one after carrying the incumbent's.
    birth = NOW
    conn.execute(
        "UPDATE strategies SET created_at = %s WHERE id = %s", (birth, draft.id)
    )

    def scored_post(hook: str, matured_at: dt.datetime) -> int:
        item_id = conn.execute(
            "INSERT INTO content_items (asset_id, kind, status) "
            "VALUES (%s, 'image', 'published') RETURNING id",
            (seed.asset_id,),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO content_attributes (content_item_id, hook_type, "
            "format, topic_cluster, cta_type, length_bucket, time_block) "
            "VALUES (%s, %s, 'talking_head', 'howto', 'follow', 'short', "
            "'morning')",
            (item_id, hook),
        )
        publication_id = conn.execute(
            "INSERT INTO publications (content_item_id, channel_id, "
            "idempotency_key, ai_disclosed, status, published_at) "
            "VALUES (%s, %s, %s, TRUE, 'published', %s) RETURNING id",
            (
                item_id,
                seed.channel_id,
                f"challenger-flow:{item_id}",
                matured_at - dt.timedelta(days=10),
            ),
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO post_scores (publication_id, matured_at, "
            "percentile_rank, composite_score) VALUES (%s, %s, 0.7, 0.7)",
            (publication_id, matured_at),
        )
        return int(publication_id)

    before = [
        scored_post("question", birth - dt.timedelta(days=3)),
        scored_post("stat", birth - dt.timedelta(days=2)),
    ]
    after_challenger = [
        scored_post("stat", birth + dt.timedelta(days=2)),
        scored_post("stat", birth + dt.timedelta(days=4)),
    ]
    after_incumbent = [scored_post("question", birth + dt.timedelta(days=3))]

    motivating, holdout = learning_stage._temporal_split(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        created_at=birth,
        attributes=predicate,
    )
    assert set(motivating) == set(before)
    assert set(holdout) == set(after_challenger)
    assert set(after_incumbent).isdisjoint(holdout)

    # Non-vacuity (criterion 2's exclusion clause): the INCUMBENT's own
    # predicate selects none of the challenger's exploration posts.
    incumbent_predicate = learning_stage._attribute_predicate(
        conn.execute(
            "SELECT constraints_json FROM strategies WHERE id = %s",
            (incumbent.id,),
        ).fetchone()[0]
    )
    assert incumbent_predicate == {"hook_type": "question"}
    _, excluded = learning_stage._temporal_split(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        created_at=birth,
        attributes=incumbent_predicate,
    )
    assert set(excluded).isdisjoint(after_challenger)
