"""
Two loop-closure fixes in the learning stage, proven on constructed rows.

1. THE FOLD SWEEP. `run_posteriors` used to fold only the ids in THIS run's
   scoring output, so a publication scored by a run that died before its
   posteriors stage was lost forever -- scored once (post_scores' primary
   key), offered never again. The fold set now comes from
   `post_scores LEFT JOIN posterior_folds`, the ledger built for exactly this
   question, and the test below kills a run between its scoring and
   posteriors stages and watches the next run sweep the orphaned scores in.

2. THE CORRELATION AUDIT CALLER. `audit_calendar_correlation` shipped with
   zero production callers; `run_promotion` now runs it as a RECORDED (never
   gating) step over the design-cycle window, skipping with a named event
   while `pairwise_correlation_ceiling` is null (it is, on disk -- 0.3 is an
   operator proposal, not a value).

CONSTRUCTED DATA, all of it, per the learning suite's standing rule.
"""

from __future__ import annotations

import pytest

from agents.hypotheses import ChannelStrategyOutput
from config import settings
from orchestrator.stages import learning_stage
from orchestrator.state_machine import create_run
from strategy import insert_strategy
from tests.seeded_learning import NOW, SMALL_BLOCKS, build_cycle
from tests.seeded_strategy import channel_payload, seed_strategy_inputs


# ---------------------------------------------------------------------------
# 1. The fold sweep
# ---------------------------------------------------------------------------


def test_a_score_row_from_a_dead_run_is_swept_into_the_next_runs_fold(
    clean_b5_tables, monkeypatch
):
    """
    Run 1 scores and DIES before its posteriors stage (nothing persisted its
    scoring output, which is exactly what an abandoned run leaves). Run 2's
    scoring finds nothing new -- everything is already in `post_scores` --
    and its posteriors stage must fold run 1's scores anyway, or they are
    lost forever in the direction that starves REQ-005's observation rate.
    """
    conn = clean_b5_tables
    monkeypatch.setattr(learning_stage, "_now", lambda: NOW)

    cycle = build_cycle(conn, seed=11, effect=0.0, blocks=SMALL_BLOCKS)
    run1 = create_run(
        conn, cycle.asset_id, "learning", learning_stage.STAGE_NAMES
    )
    scored = learning_stage.run_scoring(run1, 0, conn)
    assert scored["scored_publication_ids"], "the fixture matured nothing"
    # Run 1 dies here: its scoring output never reaches `pipeline_stages`
    # and its posteriors stage never runs. Only a 'failed' run releases the
    # (asset, pipeline) idempotency slot -- 'interrupted' still counts as
    # active (orchestrator.state_machine.ACTIVE_RUN_STATUSES), which is the
    # deliberate guard that stops a fresh run superseding one still resumable.
    # An abandoned run that a NEXT run supersedes is 'failed' by construction.
    conn.execute(
        "UPDATE pipeline_runs SET status = 'failed' WHERE id = %s",
        (run1,),
    )

    run2 = create_run(
        conn, cycle.asset_id, "learning", learning_stage.STAGE_NAMES
    )
    out = learning_stage.run_posteriors(run2, 0, conn)
    assert set(scored["scored_publication_ids"]) <= set(
        out["swept_from_earlier_runs"]
    )
    assert out["posteriors_updated"] > 0
    assert out["publications_folded"] > 0

    # And the sweep is idempotent by the same ledger that always guarded the
    # fold: a re-run offers nothing, because everything is now accounted for.
    again = learning_stage.run_posteriors(run2, 0, conn)
    assert again["publications_offered"] == 0
    assert again["posteriors_updated"] == 0


# ---------------------------------------------------------------------------
# 2. The correlation audit, recorded
# ---------------------------------------------------------------------------


def _seeded_learning_run(conn):
    seed = seed_strategy_inputs(conn, with_findings=False)
    insert_strategy(
        conn,
        asset_id=seed.asset_id,
        channel_id=seed.channel_id,
        level="channel",
        output=ChannelStrategyOutput.model_validate(channel_payload(4)),
        created_by_agent="smm",
        evidence_refs=[1],
    )
    run_id = create_run(
        conn, seed.asset_id, "learning", learning_stage.STAGE_NAMES
    )
    return seed, run_id


def test_the_audit_is_skipped_by_name_while_the_ceiling_is_null(
    clean_b5_tables, monkeypatch
):
    """
    Fail-open RECORDING: with no ceiling the audit cannot judge -- and "could
    not judge" lands in `output_json` and the event trail BY NAME instead of
    silently not happening, which is what zero callers used to mean.

    The null is injected. `pairwise_correlation_ceiling` was unset on disk until
    the operator chose 0.15 on 2026-09-19, and a test that reached this path by
    reading the file was testing the operator's to-do list. The recording
    behaviour is what matters and it is unchanged: the companion test below
    covers the ceiling-set direction.
    """
    conn = clean_b5_tables
    patched = dict(settings.load_invariants())
    patched["pairwise_correlation_ceiling"] = None
    monkeypatch.setattr(settings, "_cache", patched)
    seed, run_id = _seeded_learning_run(conn)

    output = learning_stage.run_promotion(run_id, 0, conn)
    entry = output["correlation_audit"]["channels"][str(seed.channel_id)]
    assert entry["skipped"] == "ceiling_not_configured"
    events = conn.execute(
        "SELECT count(*) FROM events "
        " WHERE category = 'learning.correlation_audit_skipped'"
    ).fetchone()[0]
    assert events == 1
    assert output["correlation_audit"]["gating"] is False


def test_with_a_ceiling_set_the_audit_runs_and_is_recorded_not_gating(
    clean_b5_tables, monkeypatch
):
    """
    With an (injected, test-scoped) ceiling the audit actually measures over
    the aligned design-cycle window and its result is RECORDED -- an empty
    window is fifteen honest `empty_table` refusals, not a pass, and the
    promotion outcome is untouched either way.
    """
    conn = clean_b5_tables
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["pairwise_correlation_ceiling"] = 0.3
    monkeypatch.setattr(settings, "_cache", patched)

    seed, run_id = _seeded_learning_run(conn)
    output = learning_stage.run_promotion(run_id, 0, conn)
    entry = output["correlation_audit"]["channels"][str(seed.channel_id)]
    assert "skipped" not in entry
    assert entry["ceiling"] == 0.3
    assert entry["passed"] is False, (
        "an empty window is unmeasurable pairs, and unmeasurable is not a pass"
    )
    assert len(entry["unmeasurable"]) == 21
    events = conn.execute(
        "SELECT count(*) FROM events "
        " WHERE category = 'learning.correlation_audit_recorded'"
    ).fetchone()[0]
    assert events == 1


def test_a_channel_with_no_vocabulary_is_recorded_as_unauditable(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched["pairwise_correlation_ceiling"] = 0.3
    monkeypatch.setattr(settings, "_cache", patched)

    seed = seed_strategy_inputs(conn, with_findings=False)
    run_id = create_run(
        conn, seed.asset_id, "learning", learning_stage.STAGE_NAMES
    )
    output = learning_stage.run_promotion(run_id, 0, conn)
    entry = output["correlation_audit"]["channels"][str(seed.channel_id)]
    assert entry["skipped"] == "no_channel_vocabulary"
