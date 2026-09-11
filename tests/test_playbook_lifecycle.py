"""
The playbook as a ledger: one live row per belief, and a reachable 'validated'.

WHAT THESE TESTS PIN (migration 029 + the learning/playbook.py lifecycle):

  * `write_playbook_entry` supersedes instead of accumulating -- a second
    write of one (scope, hypothesis) leaves ONE live row (stable id, updated
    statistics) plus a history snapshot chained to it, and the partial unique
    index makes a second live row impossible at the database;
  * `judge_playbook_entry` is the evidence gate for beliefs: REQ-005's
    sufficiency first, REQ-006's bar second, same numbers and same order as
    strategy promotion, symmetric in both directions -- so
    `is_a_rule_in_force` stops being structurally False forever;
  * the routine fold cannot demote a rule (carry-forward), and the gate can;
  * the prompt region renders live beliefs with their honest labels, and an
    empty playbook says NO VALIDATED LEARNINGS YET rather than rendering
    silence.

Every governance number is supplied EXPLICITLY by the test at the call site
(`playbook_rule_threshold` is null on disk; `evidence_thresholds` is `{}`),
per the suite-wide convention.
"""

from __future__ import annotations

import pytest

from learning.evidence import evidence_verdict, own_evidence
from learning.playbook import (
    EVIDENCE_SOURCE_OWN,
    PlaybookJudgementRefused,
    judge_playbook_entry,
    playbook_prompt_region,
    read_playbook_entries,
    write_playbook_entry,
)
from learning.posteriors import PosteriorRecord

SCOPE = "global"
HYPOTHESIS = "hook_type=question outperforms its channel's median"

#: Test-scoped governance values, the seeded-learning convention.
TEST_PRECISION = (0.9, 0.15)
TEST_SUPPORT = 0.80


def entry_kwargs(**overrides):
    kwargs = dict(
        scope=SCOPE,
        hypothesis=HYPOTHESIS,
        posterior_prob=0.6,
        ci_low=0.4,
        ci_high=0.8,
        n_obs=10,
        evidence_source=EVIDENCE_SOURCE_OWN,
        status="hypothesis",
    )
    kwargs.update(overrides)
    return kwargs


def constructed_verdict(successes: int, failures: int):
    """A real verdict from constructed own-evidence counts, via the one door."""
    return evidence_verdict(
        own_evidence(
            PosteriorRecord(
                id=0,
                scope="global",
                attribute="hook_type",
                value="question",
                alpha=1.0 + successes,
                beta=1.0 + failures,
                n_obs=successes + failures,
                prior_source="uninformative",
                prior_alpha=1.0,
                prior_beta=1.0,
            )
        ),
        kpi="composite_score",
        precision=TEST_PRECISION,
    )


# ---------------------------------------------------------------------------
# 1. Supersession: one live row, history kept
# ---------------------------------------------------------------------------


def test_a_second_write_supersedes_rather_than_accumulating(clean_b5_tables):
    conn = clean_b5_tables
    first = write_playbook_entry(conn, **entry_kwargs(posterior_prob=0.55, n_obs=5))
    second = write_playbook_entry(conn, **entry_kwargs(posterior_prob=0.70, n_obs=12))

    # The live row keeps a STABLE id and carries the new statistics.
    assert second.id == first.id
    assert second.posterior_prob == 0.70
    assert second.n_obs == 12
    assert second.superseded_by is None

    live = read_playbook_entries(conn, scope=SCOPE)
    assert [e.id for e in live] == [first.id]

    everything = read_playbook_entries(conn, scope=SCOPE, include_superseded=True)
    assert len(everything) == 2
    history = [e for e in everything if e.superseded_by is not None]
    assert len(history) == 1
    # The snapshot holds the PREVIOUS state and points at the live row.
    assert history[0].posterior_prob == 0.55
    assert history[0].n_obs == 5
    assert history[0].superseded_by == first.id


def test_the_database_refuses_a_second_live_row_for_one_belief(db_conn):
    """
    Migration 029's partial unique index, proven by VIOLATING it -- the
    executed-DML idiom `tests/test_playbook_writer.py` established. A raw
    INSERT around the writer is exactly the drift the index exists to stop.
    """
    with db_conn.transaction(force_rollback=True):
        for _ in range(1):
            db_conn.execute(
                "INSERT INTO playbook (scope, hypothesis, posterior_prob, "
                "ci_low, ci_high, n_obs, evidence_source, status) "
                "VALUES ('global', 'dup', 0.5, 0.4, 0.6, 3, 'own', "
                "'hypothesis')"
            )
        with pytest.raises(Exception) as caught:
            db_conn.execute(
                "INSERT INTO playbook (scope, hypothesis, posterior_prob, "
                "ci_low, ci_high, n_obs, evidence_source, status) "
                "VALUES ('global', 'dup', 0.6, 0.5, 0.7, 4, 'own', "
                "'hypothesis')"
            )
        assert "uq_playbook_live_scope_hypothesis" in str(caught.value)


def test_distinct_hypotheses_stay_distinct_live_rows(clean_b5_tables):
    conn = clean_b5_tables
    write_playbook_entry(conn, **entry_kwargs())
    write_playbook_entry(
        conn, **entry_kwargs(hypothesis="format=reel outperforms")
    )
    assert len(read_playbook_entries(conn)) == 2


# ---------------------------------------------------------------------------
# 2. The evidence gate: validated is reachable, symmetric, and gated
# ---------------------------------------------------------------------------


def test_sufficient_supported_evidence_validates_and_is_a_rule_in_force(
    clean_b5_tables, monkeypatch
):
    conn = clean_b5_tables
    write_playbook_entry(conn, **entry_kwargs(posterior_prob=0.92, n_obs=11))

    # 11 successes, 0 failures: half-width 0.11 < 0.15 target, mean 0.92 > bar.
    outcome = judge_playbook_entry(
        conn,
        scope=SCOPE,
        hypothesis=HYPOTHESIS,
        verdict=constructed_verdict(successes=11, failures=0),
        support_threshold=TEST_SUPPORT,
    )
    assert outcome == "validated"
    (entry,) = read_playbook_entries(conn, scope=SCOPE)
    assert entry.status == "validated"
    assert entry.first_validated_at is not None
    assert entry.last_reaffirmed_at is not None

    # And `is_a_rule_in_force` -- structurally False for the whole life of
    # the INSERT-only playbook -- is now genuinely reachable.
    from config import settings

    patched = dict(settings.load_invariants())
    patched["playbook_rule_threshold"] = TEST_SUPPORT
    monkeypatch.setattr(settings, "_cache", patched)
    assert entry.is_a_rule_in_force is True

    # A second clearing judgement reaffirms rather than re-validating.
    assert (
        judge_playbook_entry(
            conn,
            scope=SCOPE,
            hypothesis=HYPOTHESIS,
            verdict=constructed_verdict(successes=11, failures=0),
            support_threshold=TEST_SUPPORT,
        )
        == "reaffirmed"
    )


def test_sufficient_evidence_against_a_rule_demotes_it_on_the_same_bar(
    clean_b5_tables,
):
    """
    REQ-023's symmetry applied to beliefs: the SAME bar, opposite side. A
    validated entry whose own evidence now sits well under the bar -- with a
    narrow interval, so this is not a thin-evidence wobble -- goes back to
    hypothesis.
    """
    conn = clean_b5_tables
    write_playbook_entry(conn, **entry_kwargs(status="validated"))
    outcome = judge_playbook_entry(
        conn,
        scope=SCOPE,
        hypothesis=HYPOTHESIS,
        # 5 of 30: mean ~0.19, half-width well under 0.15 -- sufficient, and
        # firmly against.
        verdict=constructed_verdict(successes=5, failures=25),
        support_threshold=TEST_SUPPORT,
    )
    assert outcome == "demoted"
    (entry,) = read_playbook_entries(conn, scope=SCOPE)
    assert entry.status == "hypothesis"


def test_thin_evidence_changes_nothing_in_either_direction(clean_b5_tables):
    """
    REQ-005 on the belief tier: below the sufficiency threshold neither a
    validation nor a demotion may happen -- a single good (or bad) month is
    not a status change.
    """
    conn = clean_b5_tables
    write_playbook_entry(conn, **entry_kwargs(status="validated"))
    with pytest.raises(PlaybookJudgementRefused) as caught:
        judge_playbook_entry(
            conn,
            scope=SCOPE,
            hypothesis=HYPOTHESIS,
            # Two observations: interval nowhere near the 0.15 target.
            verdict=constructed_verdict(successes=0, failures=2),
            support_threshold=TEST_SUPPORT,
        )
    assert caught.value.reason == "insufficient_evidence"
    (entry,) = read_playbook_entries(conn, scope=SCOPE)
    assert entry.status == "validated", "a rule survives thin contrary evidence"


def test_judging_a_belief_that_does_not_exist_refuses_by_name(clean_b5_tables):
    with pytest.raises(PlaybookJudgementRefused) as caught:
        judge_playbook_entry(
            clean_b5_tables,
            scope=SCOPE,
            hypothesis="never written",
            verdict=constructed_verdict(successes=11, failures=0),
            support_threshold=TEST_SUPPORT,
        )
    assert caught.value.reason == "no_live_entry"


def test_the_routine_fold_cannot_demote_a_rule_but_the_gate_can(
    clean_b5_tables,
):
    """
    The carry-forward rule: a monthly re-fold that writes status='hypothesis'
    over a validated live row keeps 'validated' -- accumulation reports
    evidence, only the gate relabels it.
    """
    conn = clean_b5_tables
    write_playbook_entry(conn, **entry_kwargs(status="validated"))
    refolded = write_playbook_entry(
        conn, **entry_kwargs(posterior_prob=0.5, n_obs=20, status="hypothesis")
    )
    assert refolded.status == "validated"
    assert refolded.posterior_prob == 0.5, "the statistics still moved"


# ---------------------------------------------------------------------------
# 3. The prompt region -- the string the strategy prompts actually receive
# ---------------------------------------------------------------------------


def test_an_empty_playbook_says_so_in_words_not_in_silence(clean_b5_tables):
    region = playbook_prompt_region(clean_b5_tables)
    assert "NO VALIDATED LEARNINGS YET" in region


def test_the_region_renders_live_beliefs_with_their_honest_labels(
    clean_b5_tables,
):
    conn = clean_b5_tables
    write_playbook_entry(conn, **entry_kwargs(posterior_prob=0.62, n_obs=4))
    write_playbook_entry(
        conn,
        **entry_kwargs(
            hypothesis="format=reel outperforms",
            posterior_prob=0.9,
            n_obs=30,
            status="validated",
        ),
    )
    region = playbook_prompt_region(conn)
    assert "HYPOTHESIS UNDER TEST" in region
    assert "VALIDATED" in region
    assert "n_obs=4" in region and "n_obs=30" in region

    # Superseded history must NOT leak into a prompt: re-fold the first
    # belief and check the old numbers are gone.
    write_playbook_entry(conn, **entry_kwargs(posterior_prob=0.65, n_obs=6))
    region = playbook_prompt_region(conn)
    assert "n_obs=6" in region
    assert "n_obs=4" not in region
