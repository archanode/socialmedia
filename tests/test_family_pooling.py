"""
Family pooling of hook/topic labels across brands (migration 041, 2026-11-25).

EVERY ROW IN THIS FILE IS CONSTRUCTED. Brands, labels, counts and genres are
invented; nothing here is evidence about any audience. These tests are about
MECHANISM: that `read_pooled_posterior` adds family borrowing exactly as
.planning/PLAN-cross-brand-family-pooling.md §3 states, that it never grows the
`k` cap or the brand's own `n_obs`, and that turning it off reproduces the
exact-label reader byte for byte.

Expected values are computed BY HAND from the §3 formulas. `k`, `rho` and the
family factor are passed explicitly, the convention tests/test_posteriors.py
states: reading the governance file would ratify the operator's numbers, not
test the maths (tests/test_governance_baseline.py pins those).
"""

from __future__ import annotations

import random

import pytest

from learning.evidence import own_evidence
from learning.families import (
    SOURCE_OPERATOR,
    SOURCE_SMM,
    backfill_assignments,
    family_coherence,
    family_definitions,
    family_map,
    unmapped_labels,
    write_family_assignments,
)
from learning.posteriors import read_pooled_posterior, update_posterior

K = 20.0
RHO = 0.25
PHI = 0.5


def brand(conn, slug):
    return int(conn.execute(
        "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') RETURNING id",
        (slug, slug),
    ).fetchone()[0])


def fold(conn, asset_id, attribute, value, successes, failures):
    """The per-brand fold writes the brand row AND the portfolio row."""
    for scope, aid in (("asset", asset_id), ("global", None)):
        kwargs = {"asset_id": aid} if aid is not None else {}
        update_posterior(conn, scope=scope, attribute=attribute, value=value,
                         successes=successes, failures=failures, **kwargs)


def assign(conn, asset_id, attribute, mapping, source=SOURCE_OPERATOR):
    return write_family_assignments(conn, asset_id=asset_id, attribute=attribute,
                                    assignments=mapping, source=source)


def read(conn, asset_id, value, genres, *, phi=PHI, attribute="hook_type", families=None):
    return read_pooled_posterior(
        conn, asset_id=asset_id, attribute=attribute, value=value, genres=genres,
        k=K, cross_genre_factor=RHO, family_factor=phi,
        families=family_map(conn) if families is None else families,
    )


@pytest.fixture
def portfolio(clean_b5_tables):
    conn = clean_b5_tables
    gin = brand(conn, "constructed-gin")
    vip = brand(conn, "constructed-vip")
    chess = brand(conn, "constructed-chess")
    return conn, gin, vip, chess, {gin: "card", vip: "card", chess: "chess"}


# --------------------------------------------------------------------------- arithmetic


def test_a_thin_label_borrows_from_its_family_computed_by_hand(portfolio):
    conn, gin, vip, chess, genres = portfolio
    fold(conn, vip, "hook_type", "question_first", 1, 2)       # the subject, own n = 3
    fold(conn, gin, "hook_type", "question", 40, 10)           # same genre sibling
    fold(conn, vip, "hook_type", "choice_question", 2, 2)      # the brand's OWN sibling
    fold(conn, chess, "hook_type", "position_question", 3, 7)  # cross-genre sibling
    assign(conn, gin, "hook_type", {"question": "question"})
    assign(conn, vip, "hook_type", {"question_first": "question", "choice_question": "question"})
    assign(conn, chess, "hook_type", {"position_question": "question"})

    pooled = read(conn, vip, "question_first", genres)

    # No other brand holds `question_first`: exact borrowing is 0, budget = 20.
    # Within (gin + vip's own sibling): s = 42, f = 12, n = 54 -> 20 slots x 0.5.
    # Cross (chess) gets 20 - 20 = 0 slots.
    p_w = (1 + 42) / (2 + 54)
    m = PHI * 20
    assert pooled.m_within == 0 and pooled.m_cross == 0
    assert pooled.m_family_within == pytest.approx(m)
    assert pooled.m_family_cross == 0
    assert pooled.prior_pseudo_obs == pytest.approx(m)
    assert pooled.record.prior_alpha == pytest.approx(1 + m * p_w)
    assert pooled.record.prior_beta == pytest.approx(1 + m * (1 - p_w))
    assert pooled.record.alpha == pytest.approx(1 + m * p_w + 1)
    assert pooled.record.beta == pytest.approx(1 + m * (1 - p_w) + 2)
    assert pooled.record.n_obs == 3
    assert pooled.family == "question" and pooled.n_family_within == 54


def test_cross_genre_family_evidence_is_discounted_twice(portfolio):
    conn, gin, vip, chess, genres = portfolio
    fold(conn, vip, "hook_type", "question_first", 1, 2)
    fold(conn, gin, "hook_type", "question", 6, 2)             # within, n = 8
    fold(conn, chess, "hook_type", "position_question", 3, 7)  # cross, n = 10
    assign(conn, gin, "hook_type", {"question": "question"})
    assign(conn, vip, "hook_type", {"question_first": "question"})
    assign(conn, chess, "hook_type", {"position_question": "question"})

    pooled = read(conn, vip, "question_first", genres)

    # within: 8 slots x 0.5 = 4.  cross: min(20 - 8, 10) = 10 slots x 0.5 x 0.25.
    m_w, m_c = PHI * 8, PHI * RHO * 10
    p_w, p_c = (1 + 6) / (2 + 8), (1 + 3) / (2 + 10)
    p = (m_w * p_w + m_c * p_c) / (m_w + m_c)
    assert pooled.m_family_within == pytest.approx(m_w)
    assert pooled.m_family_cross == pytest.approx(m_c)
    assert pooled.record.prior_alpha == pytest.approx(1 + (m_w + m_c) * p)


def test_exact_label_borrowing_keeps_priority_and_the_cap_never_grows(portfolio):
    conn, gin, vip, _chess, genres = portfolio
    fold(conn, vip, "hook_type", "question", 1, 2)
    fold(conn, gin, "hook_type", "question", 30, 10)           # exact, same genre: fills k
    fold(conn, gin, "hook_type", "question_first", 50, 50)     # a sibling that must not enter
    assign(conn, gin, "hook_type", {"question": "question", "question_first": "question"})
    assign(conn, vip, "hook_type", {"question": "question"})

    pooled = read(conn, vip, "question", genres)

    assert pooled.m_within == pytest.approx(K)
    assert pooled.m_family == 0 and pooled.family is None
    assert pooled.prior_pseudo_obs == pytest.approx(K)


def test_borrowed_mass_never_exceeds_k_on_random_portfolios(portfolio):
    conn, gin, vip, chess, genres = portfolio
    rng = random.Random(20261125)
    labels = ["l0", "l1", "l2", "l3"]
    for aid in (gin, vip, chess):
        for label in labels:
            fold(conn, aid, "hook_type", label, rng.randint(0, 30), rng.randint(0, 30))
        assign(conn, aid, "hook_type", {label: "question" for label in labels})
    families = family_map(conn)
    for aid in (gin, vip, chess):
        for label in labels:
            for phi in (0.0, 0.3, 1.0):
                pooled = read(conn, aid, label, genres, phi=phi, families=families)
                assert pooled.prior_pseudo_obs <= K + 1e-9
                own = read_pooled_posterior(
                    conn, asset_id=aid, attribute="hook_type", value=label,
                    genres=genres, k=K, cross_genre_factor=RHO, family_factor=0.0,
                    families=families,
                )
                assert pooled.record.n_obs == own.record.n_obs


# --------------------------------------------------------------------------- off == before


def _same(a, b):
    assert a.record == b.record
    assert a.prior_pseudo_obs == b.prior_pseudo_obs
    assert (a.m_within, a.m_cross, a.n_within, a.n_cross) == (b.m_within, b.m_cross, b.n_within, b.n_cross)
    assert a.m_family == 0 and a.family is None


def test_factor_zero_reproduces_the_exact_label_reader(portfolio):
    conn, gin, vip, chess, genres = portfolio
    fold(conn, vip, "hook_type", "question_first", 1, 2)
    fold(conn, gin, "hook_type", "question", 40, 10)
    fold(conn, chess, "hook_type", "question_first", 3, 3)
    assign(conn, gin, "hook_type", {"question": "question"})
    assign(conn, vip, "hook_type", {"question_first": "question"})

    _same(read(conn, vip, "question_first", genres, phi=0.0),
          read(conn, vip, "question_first", genres, phi=PHI, families={}))


def test_an_unmapped_label_and_a_null_family_read_exactly_as_before(portfolio):
    conn, gin, vip, _chess, genres = portfolio
    fold(conn, vip, "hook_type", "odd_label", 1, 2)
    fold(conn, vip, "hook_type", "clip_name", 1, 1)
    fold(conn, gin, "hook_type", "question", 40, 10)
    assign(conn, gin, "hook_type", {"question": "question"})
    assign(conn, vip, "hook_type", {"clip_name": None})

    for value in ("odd_label", "clip_name"):
        _same(read(conn, vip, value, genres),
              read(conn, vip, value, genres, phi=0.0))
    assert (vip, "hook_type", "odd_label") in unmapped_labels(conn)
    assert (vip, "hook_type", "clip_name") not in unmapped_labels(conn)


def test_columns_without_families_never_borrow_from_families(portfolio):
    conn, gin, vip, _chess, genres = portfolio
    fold(conn, vip, "cta_type", "soft", 1, 2)
    fold(conn, gin, "cta_type", "hard", 40, 10)
    pooled = read(conn, vip, "soft", genres, attribute="cta_type")
    assert pooled.m_family == 0


def test_own_evidence_sees_none_of_the_family(portfolio):
    """REQ-005/006: eligibility and validation read own evidence only."""
    conn, gin, vip, _chess, genres = portfolio
    fold(conn, vip, "hook_type", "question_first", 3, 0)
    fold(conn, gin, "hook_type", "question", 400, 10)
    assign(conn, gin, "hook_type", {"question": "question"})
    assign(conn, vip, "hook_type", {"question_first": "question"})

    on = read(conn, vip, "question_first", genres)
    off = read(conn, vip, "question_first", genres, phi=0.0)
    assert on.record.mean > off.record.mean     # the family did lend
    # The sufficiency inputs (own alpha/beta/n, prior subtracted) are identical.
    # `posterior_prob` is belief STRENGTH and may carry the borrowed prior --
    # exact-label pooling already works that way (OwnEvidence's docstring).
    a, b = own_evidence(on.record), own_evidence(off.record)
    assert (a.alpha, a.beta, a.n_obs) == (b.alpha, b.beta, b.n_obs)


# --------------------------------------------------------------------------- assignments


def test_the_smm_never_overwrites_an_operator_assignment(portfolio):
    conn, gin, *_ = portfolio
    assign(conn, gin, "hook_type", {"question": "question"}, SOURCE_OPERATOR)
    out = assign(conn, gin, "hook_type", {"question": "teach", "new_one": "teach"}, SOURCE_SMM)
    assert out["kept_operator"] == ["question"] and out["written"] == ["new_one"]
    assert family_map(conn)[(gin, "hook_type", "question")] == "question"
    out = assign(conn, gin, "hook_type", {"new_one": "statement"}, SOURCE_OPERATOR)
    assert family_map(conn)[(gin, "hook_type", "new_one")] == "statement"


def test_a_family_outside_the_closed_list_is_refused(portfolio):
    conn, gin, *_ = portfolio
    with pytest.raises(ValueError):
        assign(conn, gin, "hook_type", {"question": "not_a_family"}, SOURCE_SMM)


def test_insert_strategy_records_the_smm_declared_families(portfolio):
    from strategy import _record_label_families

    conn, gin, *_ = portfolio
    _record_label_families(conn, asset_id=gin, strategy_id=0, constraints={
        "vocabulary": {"hook_type": ["question"], "hook_family": {"question": "question"},
                       "topic_cluster": ["rules"], "topic_family": {"rules": "learn"}}})
    fm = family_map(conn)
    assert fm[(gin, "hook_type", "question")] == "question"
    assert fm[(gin, "topic_cluster", "rules")] == "learn"
    # A strategy without maps (pre-2026-11-25 prompt) writes nothing.
    _record_label_families(conn, asset_id=gin, strategy_id=0,
                           constraints={"vocabulary": {"hook_type": ["x"]}})
    assert (gin, "hook_type", "x") not in family_map(conn)


# --------------------------------------------------------------------------- coherence


def test_coherence_flags_disjoint_siblings_and_passes_alike_ones(portfolio):
    conn, gin, vip, _chess, _genres = portfolio
    fold(conn, gin, "hook_type", "question", 45, 5)      # ~0.9, n = 50
    fold(conn, vip, "hook_type", "question_first", 5, 45)  # ~0.1, n = 50
    fold(conn, gin, "hook_type", "tip", 20, 20)
    fold(conn, vip, "hook_type", "tip_statement", 22, 18)
    assign(conn, gin, "hook_type", {"question": "question", "tip": "teach"})
    assign(conn, vip, "hook_type", {"question_first": "question", "tip_statement": "teach"})

    report = {(r["attribute"], r["family"]): r for r in family_coherence(conn)}
    assert report[("hook_type", "question")]["incoherent"] is True
    assert report[("hook_type", "teach")]["incoherent"] is False


# --------------------------------------------------------------------------- config + schema


def test_the_approved_backfill_uses_only_closed_list_families():
    rows = backfill_assignments()  # raises on a family outside the closed list
    assert rows and {a for _, a, _, _ in rows} == {"hook_type", "topic_cluster"}
    assert len({(s, a, l) for s, a, l, _ in rows}) == len(rows)


def test_channel_vocabulary_holds_family_maps_to_exact_coverage():
    from agents.hypotheses import ChannelVocabulary

    base = dict(hook_type=["question", "tip"], format=["reel"], topic_cluster=["rules"],
                cta_type=["c"], length_bucket=["s"], time_block=["m"],
                format_lanes={"reel": "video"})
    assert ChannelVocabulary.model_validate(base).hook_family == {}  # old strategies
    ok = ChannelVocabulary.model_validate(
        {**base, "hook_family": {"question": "question", "tip": "teach"}})
    assert "hook_family" not in ok.columns() and "topic_family" not in ok.columns()
    for bad in ({"hook_family": {"question": "question"}},
                {"hook_family": {"question": "question", "tip": "teach", "x": "teach"}},
                {"topic_family": {"rules": "nope"}}):
        with pytest.raises(ValueError):
            ChannelVocabulary.model_validate({**base, **bad})


def test_the_smm_prompt_lists_every_family():
    from strategy.cascade import _family_lines

    text = "\n".join(_family_lines())
    for column in ("hook_type", "topic_cluster"):
        for family in family_definitions(column):
            assert f"`{family}`" in text
