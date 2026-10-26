"""
Per-brand beliefs (migration 037) and the pooled read that serves them.

EVERY ROW IN THIS FILE IS CONSTRUCTED. The brands are invented, the counts are
invented, and the genres are labels on invented rows. Nothing here is evidence
about gin rummy, chess or any audience -- it is evidence about MECHANISM: that
`read_pooled_posterior` computes PLAN-per-brand-learning.md section 3 exactly, that the
prior it borrows can never pass for the brand's own evidence, and that the
database refuses the shapes the plan rules out.

Expected values are computed BY HAND in each test from the section 3 formulas, never by
calling the function under test a second way. `rho` and `k` are supplied
explicitly (the convention `tests/test_posteriors.py` states): a test that read
the governance file would be ratifying the operator's numbers, not the maths.
"""

from __future__ import annotations

import psycopg
import pytest

from learning.evidence import evidence_verdict, own_evidence
from learning.playbook import (
    EVIDENCE_SOURCE_OWN_POOLED,
    judge_playbook_entry,
    read_playbook_entries,
    render_for_agent_context,
    write_playbook_entry,
)
from learning.posteriors import (
    PRIOR_SOURCE_PORTFOLIO,
    BackfillRefused,
    HierarchyBroken,
    PriorScopeRefused,
    audit_hierarchy,
    backfill_asset_level,
    make_confidence_bandit,
    read_pooled_posterior,
    read_posterior,
    seed_prior,
    update_posterior,
)

K = 20.0
RHO = 0.25
#: A precision any interval clears -- these tests are about which BAR a belief
#: is judged against, not about sufficiency, which tests/test_learning_evidence.py owns.
LOOSE_PRECISION = (0.9, 0.5)


def brand(conn, slug):
    return int(
        conn.execute(
            "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') "
            "RETURNING id",
            (slug, slug),
        ).fetchone()[0]
    )


def fold(conn, asset_id, attribute, value, successes, failures):
    """What the per-brand fold will do: the brand row AND the portfolio row."""
    update_posterior(
        conn,
        scope="asset",
        asset_id=asset_id,
        attribute=attribute,
        value=value,
        successes=successes,
        failures=failures,
    )
    update_posterior(
        conn,
        scope="global",
        attribute=attribute,
        value=value,
        successes=successes,
        failures=failures,
    )


@pytest.fixture
def portfolio(clean_b5_tables):
    """Two card brands and one chess brand, plus their genre map."""
    conn = clean_b5_tables
    gin = brand(conn, "constructed-gin")
    vip = brand(conn, "constructed-vip")
    chess = brand(conn, "constructed-chess")
    genres = {gin: "card", vip: "card", chess: "chess"}
    return conn, gin, vip, chess, genres


# ---------------------------------------------------------------------------
# 1. The arithmetic, closed form
# ---------------------------------------------------------------------------


def test_the_pooled_record_is_the_plan_formula_computed_by_hand(portfolio):
    conn, gin, _vip, chess, genres = portfolio
    fold(conn, gin, "hook_type", "question", 120, 30)
    fold(conn, chess, "hook_type", "question", 6, 24)

    pooled = read_pooled_posterior(
        conn,
        asset_id=chess,
        attribute="hook_type",
        value="question",
        genres=genres,
        k=K,
        cross_genre_factor=RHO,
    )

    # chess has no same-genre sibling: N_w = 0, so m_w = 0 and everything it
    # borrows is gin at rho. p_c = (1 + 120) / (2 + 150); m_c = 0.25 * min(20, 150).
    p_cross = 121 / 152
    m = 0.25 * 20
    prior_alpha = 1 + m * p_cross
    prior_beta = 1 + m * (1 - p_cross)
    assert pooled.m_within == 0
    assert pooled.m_cross == pytest.approx(m)
    assert pooled.prior_pseudo_obs == pytest.approx(5.0)
    assert pooled.record.prior_alpha == pytest.approx(prior_alpha)
    assert pooled.record.prior_beta == pytest.approx(prior_beta)
    assert pooled.record.alpha == pytest.approx(prior_alpha + 6)
    assert pooled.record.beta == pytest.approx(prior_beta + 24)
    assert pooled.record.n_obs == 30
    assert pooled.record.prior_source == PRIOR_SOURCE_PORTFOLIO
    assert pooled.record.scope == "asset" and pooled.record.asset_id == chess


def test_the_brands_own_genre_fills_the_cap_before_another_genre(portfolio):
    conn, gin, vip, chess, genres = portfolio
    fold(conn, gin, "format", "reel", 30, 10)
    fold(conn, vip, "format", "reel", 8, 2)
    fold(conn, chess, "format", "reel", 3, 27)

    pooled = read_pooled_posterior(
        conn,
        asset_id=gin,
        attribute="format",
        value="reel",
        genres=genres,
        k=K,
        cross_genre_factor=RHO,
    )
    # VIP is gin's genre: m_w = min(20, 10) = 10. Chess tops up the remaining
    # 10 of the cap at rho: m_c = 0.25 * min(20 - 10, 30) = 2.5.
    p_within = (1 + 8) / (2 + 10)
    p_cross = (1 + 3) / (2 + 30)
    assert pooled.m_within == pytest.approx(10.0)
    assert pooled.m_cross == pytest.approx(2.5)
    p = (10 * p_within + 2.5 * p_cross) / 12.5
    assert pooled.record.prior_alpha == pytest.approx(1 + 12.5 * p)
    assert pooled.record.prior_beta == pytest.approx(1 + 12.5 * (1 - p))


def test_a_full_genre_leaves_nothing_for_another_genre(portfolio):
    conn, gin, vip, chess, genres = portfolio
    fold(conn, gin, "cta_type", "download", 5, 5)
    fold(conn, vip, "cta_type", "download", 40, 10)
    fold(conn, chess, "cta_type", "download", 1, 49)

    pooled = read_pooled_posterior(
        conn, asset_id=gin, attribute="cta_type", value="download",
        genres=genres, k=K, cross_genre_factor=RHO,
    )
    assert pooled.m_within == pytest.approx(20.0)
    assert pooled.m_cross == 0
    assert pooled.p_within == pytest.approx(41 / 52)


def test_a_chess_brand_is_not_drowned_by_gin_rummy(portfolio):
    """
    The reason for the cap. Gin 150 obs at 0.8, chess 30 obs at 0.2: chess's
    pooled mean stays below one half -- even with NO genre discount at all,
    because the cap alone limits gin to 20 observations' worth.
    """
    conn, gin, _vip, chess, genres = portfolio
    fold(conn, gin, "topic_cluster", "tips", 120, 30)
    fold(conn, chess, "topic_cluster", "tips", 6, 24)
    for rho in (RHO, 1.0):
        pooled = read_pooled_posterior(
            conn, asset_id=chess, attribute="topic_cluster", value="tips",
            genres=genres, k=K, cross_genre_factor=rho,
        )
        assert pooled.record.mean < 0.5, rho
        assert pooled.prior_pseudo_obs <= K


def test_the_prior_never_claims_more_evidence_than_exists(portfolio):
    conn, gin, vip, _chess, genres = portfolio
    fold(conn, gin, "length_bucket", "short", 4, 4)
    fold(conn, vip, "length_bucket", "short", 2, 1)
    pooled = read_pooled_posterior(
        conn, asset_id=gin, attribute="length_bucket", value="short",
        genres=genres, k=K, cross_genre_factor=RHO,
    )
    # Only VIP's 3 observations exist outside gin: m <= N_-a.
    assert pooled.prior_pseudo_obs == pytest.approx(3.0)


def test_a_brand_alone_borrows_nothing(portfolio):
    conn, gin, _vip, _chess, genres = portfolio
    fold(conn, gin, "time_block", "evening", 7, 3)
    pooled = read_pooled_posterior(
        conn, asset_id=gin, attribute="time_block", value="evening",
        genres=genres, k=K, cross_genre_factor=RHO,
    )
    assert pooled.prior_pseudo_obs == 0
    assert pooled.record.prior_alpha == 1 and pooled.record.prior_beta == 1
    assert pooled.record.mean == pytest.approx(8 / 12)
    assert pooled.record.prior_source == "uninformative"


def test_leave_one_out_never_counts_the_brands_own_posts_in_its_prior(portfolio):
    """
    Only the brand's own row changes. If its own posts leaked into the prior,
    the prior would move with them; it must not move at all.
    """
    conn, gin, vip, _chess, genres = portfolio
    fold(conn, vip, "hook_type", "stat", 10, 10)
    fold(conn, gin, "hook_type", "stat", 1, 1)
    before = read_pooled_posterior(
        conn, asset_id=gin, attribute="hook_type", value="stat",
        genres=genres, k=K, cross_genre_factor=RHO,
    )
    fold(conn, gin, "hook_type", "stat", 50, 0)
    after = read_pooled_posterior(
        conn, asset_id=gin, attribute="hook_type", value="stat",
        genres=genres, k=K, cross_genre_factor=RHO,
    )
    assert after.record.prior_alpha == pytest.approx(before.record.prior_alpha)
    assert after.record.prior_beta == pytest.approx(before.record.prior_beta)
    assert after.record.n_obs == 52


def test_a_genre_factor_of_zero_means_other_genres_never_lend(portfolio):
    conn, gin, _vip, chess, genres = portfolio
    fold(conn, gin, "format", "carousel", 90, 10)
    fold(conn, chess, "format", "carousel", 2, 2)
    pooled = read_pooled_posterior(
        conn, asset_id=chess, attribute="format", value="carousel",
        genres=genres, k=K, cross_genre_factor=0.0,
    )
    assert pooled.prior_pseudo_obs == 0


def test_a_brand_with_no_genre_borrows_everything_at_the_discount(portfolio):
    """Missing genre is the direction that borrows LESS, never more."""
    conn, gin, vip, _chess, genres = portfolio
    fold(conn, gin, "format", "story", 5, 5)
    fold(conn, vip, "format", "story", 30, 10)
    without_gin_genre = {vip: "card"}
    pooled = read_pooled_posterior(
        conn, asset_id=gin, attribute="format", value="story",
        genres=without_gin_genre, k=K, cross_genre_factor=RHO,
    )
    assert pooled.m_within == 0
    assert pooled.m_cross == pytest.approx(RHO * 20)


# ---------------------------------------------------------------------------
# 2. REQ-005 / REQ-006: borrowed mass is never own evidence
# ---------------------------------------------------------------------------


def test_own_evidence_of_a_pooled_record_is_exactly_the_brands_own_posts(portfolio):
    conn, gin, vip, _chess, genres = portfolio
    fold(conn, vip, "hook_type", "story", 90, 10)
    fold(conn, gin, "hook_type", "story", 2, 1)
    pooled = read_pooled_posterior(
        conn, asset_id=gin, attribute="hook_type", value="story",
        genres=genres, k=K, cross_genre_factor=RHO,
    )
    own = own_evidence(pooled.record)
    assert (own.alpha, own.beta) == pytest.approx((3.0, 2.0))
    assert own.n_obs == 3
    assert pooled.own_mean == pytest.approx(3 / 5)


def test_a_thin_brand_with_a_confident_borrowed_mean_is_still_insufficient(portfolio):
    """
    The laundering trap at the brand level: the pooled mean is above 0.8 on
    other brands' posts, and sufficiency -- computed on own evidence only --
    still refuses.
    """
    conn, gin, vip, _chess, genres = portfolio
    fold(conn, vip, "hook_type", "tease", 95, 5)
    fold(conn, gin, "hook_type", "tease", 2, 0)
    pooled = read_pooled_posterior(
        conn, asset_id=gin, attribute="hook_type", value="tease",
        genres=genres, k=K, cross_genre_factor=RHO,
    )
    assert pooled.record.mean > 0.8
    verdict = evidence_verdict(
        own_evidence(pooled.record), kpi="composite_score", precision=(0.9, 0.1)
    )
    assert not verdict.threshold_met
    assert verdict.n_obs == 2


def test_an_asset_rule_must_clear_the_bar_on_pooled_and_on_own_only(portfolio):
    """Operator decision 1: both, or it stays a hypothesis."""
    conn, gin, vip, _chess, genres = portfolio
    fold(conn, vip, "hook_type", "dare", 95, 5)
    fold(conn, gin, "hook_type", "dare", 3, 2)
    pooled = read_pooled_posterior(
        conn, asset_id=gin, attribute="hook_type", value="dare",
        genres=genres, k=K, cross_genre_factor=RHO,
    )
    assert pooled.record.mean >= 0.8 > pooled.own_mean

    write_playbook_entry(
        conn,
        scope="asset",
        asset_id=gin,
        hypothesis="hook_type=dare lifts composite_score",
        posterior_prob=pooled.record.mean,
        ci_low=0.6,
        ci_high=0.95,
        n_obs=pooled.own_n,
        evidence_source=EVIDENCE_SOURCE_OWN_POOLED,
        status="hypothesis",
        prior_pseudo_obs=pooled.prior_pseudo_obs,
    )
    verdict = evidence_verdict(
        own_evidence(pooled.record), kpi="composite_score", precision=LOOSE_PRECISION
    )
    outcome = judge_playbook_entry(
        conn,
        scope="asset",
        asset_id=gin,
        hypothesis="hook_type=dare lifts composite_score",
        verdict=verdict,
        support_threshold=0.8,
        own_posterior_prob=pooled.own_mean,
    )
    assert outcome == "still_hypothesis"

    fold(conn, gin, "hook_type", "dare", 30, 0)
    pooled = read_pooled_posterior(
        conn, asset_id=gin, attribute="hook_type", value="dare",
        genres=genres, k=K, cross_genre_factor=RHO,
    )
    verdict = evidence_verdict(
        own_evidence(pooled.record), kpi="composite_score", precision=LOOSE_PRECISION
    )
    assert judge_playbook_entry(
        conn,
        scope="asset",
        asset_id=gin,
        hypothesis="hook_type=dare lifts composite_score",
        verdict=verdict,
        support_threshold=0.8,
        own_posterior_prob=pooled.own_mean,
    ) == "validated"


def test_judging_a_brand_belief_without_its_own_only_posterior_is_refused(portfolio):
    conn, gin, _vip, _chess, _genres = portfolio
    fold(conn, gin, "hook_type", "x", 5, 0)
    verdict = evidence_verdict(
        own_evidence(read_posterior(conn, scope="asset", asset_id=gin,
                                    attribute="hook_type", value="x")),
        kpi="composite_score",
        precision=LOOSE_PRECISION,
    )
    with pytest.raises(ValueError, match="both or neither"):
        judge_playbook_entry(
            conn, scope="asset", asset_id=gin, hypothesis="h", verdict=verdict,
            support_threshold=0.8,
        )


def test_the_brand_bandit_reads_its_own_count_never_the_pool(portfolio):
    """T-06-11 at the brand level: another brand's posts buy no confidence."""
    conn, gin, vip, _chess, _genres = portfolio
    fold(conn, vip, "format", "reel", 80, 20)
    fold(conn, gin, "format", "reel", 2, 1)
    bandit = make_confidence_bandit(conn, scope="asset", asset_id=gin)
    assert bandit({"format": "reel"}) == 3.0
    assert bandit.as_output()["belief_asset_id"] == gin
    assert make_confidence_bandit(conn)({"format": "reel"}) == 103.0


# ---------------------------------------------------------------------------
# 3. Refusals: the shapes the plan rules out
# ---------------------------------------------------------------------------


def test_a_missing_brand_row_is_none_not_the_portfolio(portfolio):
    conn, gin, vip, _chess, genres = portfolio
    fold(conn, vip, "format", "reel", 9, 1)
    assert read_pooled_posterior(
        conn, asset_id=gin, attribute="format", value="reel",
        genres=genres, k=K, cross_genre_factor=RHO,
    ) is None


def test_a_brand_row_with_no_portfolio_row_is_refused(portfolio):
    conn, gin, _vip, _chess, genres = portfolio
    update_posterior(conn, scope="asset", asset_id=gin, attribute="a",
                     value="b", successes=1, failures=1)
    with pytest.raises(HierarchyBroken):
        read_pooled_posterior(conn, asset_id=gin, attribute="a", value="b",
                              genres=genres, k=K, cross_genre_factor=RHO)


def test_a_prior_can_only_be_seeded_at_the_portfolio(portfolio):
    conn, gin, _vip, _chess, _genres = portfolio
    with pytest.raises(PriorScopeRefused):
        seed_prior(conn, scope="asset", attribute="a", value="b",
                   alpha0=2.0, beta0=1.0, source="uninformative")
    with pytest.raises(PriorScopeRefused):
        seed_prior(conn, scope="global", attribute="a", value="b",
                   alpha0=2.0, beta0=1.0, source=PRIOR_SOURCE_PORTFOLIO)


def test_the_database_refuses_an_informative_brand_row(portfolio):
    """037's second door, shut where no writer can forget it."""
    conn, gin, _vip, _chess, _genres = portfolio
    with conn.transaction(force_rollback=True):
        with pytest.raises(psycopg.errors.CheckViolation) as caught:
            conn.execute(
                "INSERT INTO posteriors (scope, asset_id, attribute, value, "
                "alpha, beta, n_obs, prior_source, prior_alpha, prior_beta) "
                "VALUES ('asset', %s, 'a', 'b', 9, 2, 0, 'competitor', 9, 2)",
                (gin,),
            )
        assert "posteriors_asset_rows_uninformative" in str(caught.value)


def test_the_database_refuses_a_scope_and_key_that_disagree(portfolio):
    conn, gin, _vip, _chess, _genres = portfolio
    for scope, asset_id in (("global", gin), ("asset", None)):
        with conn.transaction(force_rollback=True):
            with pytest.raises(psycopg.errors.CheckViolation) as caught:
                conn.execute(
                    "INSERT INTO posteriors (scope, asset_id, attribute, value) "
                    "VALUES (%s, %s, 'a', 'b')",
                    (scope, asset_id),
                )
            assert "posteriors_scope_key_shape" in str(caught.value)


def test_two_brands_and_the_portfolio_hold_one_belief_each(portfolio):
    """The partial indexes: same (attribute, value), three rows, no merging."""
    conn, gin, vip, _chess, _genres = portfolio
    fold(conn, gin, "format", "reel", 1, 0)
    fold(conn, vip, "format", "reel", 0, 1)
    fold(conn, gin, "format", "reel", 1, 0)
    g = read_posterior(conn, scope="asset", asset_id=gin, attribute="format", value="reel")
    v = read_posterior(conn, scope="asset", asset_id=vip, attribute="format", value="reel")
    p = read_posterior(conn, scope="global", attribute="format", value="reel")
    assert (g.n_obs, v.n_obs, p.n_obs) == (2, 1, 3)
    assert audit_hierarchy(conn) == ()


# ---------------------------------------------------------------------------
# 4. The playbook: one live row per belief PER BRAND, never re-homed
# ---------------------------------------------------------------------------


def _entry(**overrides):
    base = dict(
        scope="global",
        hypothesis="format=reel lifts composite_score",
        posterior_prob=0.6,
        ci_low=0.4,
        ci_high=0.75,
        n_obs=10,
        evidence_source="own",
        status="hypothesis",
    )
    base.update(overrides)
    return base


def test_a_brand_entry_never_touches_the_portfolio_or_another_brand(portfolio):
    """
    The re-homing bug: the supersede UPDATE used to set asset_id from the
    caller, so a brand writing a hypothesis the portfolio held would have moved
    the portfolio's live row onto that brand.
    """
    conn, gin, vip, _chess, _genres = portfolio
    write_playbook_entry(conn, **_entry())
    write_playbook_entry(conn, **_entry(scope="asset", asset_id=gin,
                                        evidence_source=EVIDENCE_SOURCE_OWN_POOLED,
                                        posterior_prob=0.7, prior_pseudo_obs=5.0))
    write_playbook_entry(conn, **_entry(scope="asset", asset_id=vip,
                                        evidence_source=EVIDENCE_SOURCE_OWN_POOLED,
                                        posterior_prob=0.3, prior_pseudo_obs=20.0))
    # A re-fold of gin supersedes gin's row only.
    write_playbook_entry(conn, **_entry(scope="asset", asset_id=gin,
                                        evidence_source=EVIDENCE_SOURCE_OWN_POOLED,
                                        posterior_prob=0.72, prior_pseudo_obs=4.0))

    live = {(e.scope, e.asset_id): e for e in read_playbook_entries(conn)}
    assert set(live) == {("global", None), ("asset", gin), ("asset", vip)}
    assert live[("global", None)].posterior_prob == pytest.approx(0.6)
    assert live[("asset", vip)].posterior_prob == pytest.approx(0.3)
    assert live[("asset", gin)].posterior_prob == pytest.approx(0.72)
    assert live[("asset", gin)].prior_pseudo_obs == pytest.approx(4.0)
    history = [
        e for e in read_playbook_entries(conn, include_superseded=True)
        if e.superseded_by is not None
    ]
    assert [(e.asset_id, e.prior_pseudo_obs) for e in history] == [(gin, 5.0)]


def test_a_brand_entry_needs_a_brand_and_the_portfolio_none(portfolio):
    conn, gin, _vip, _chess, _genres = portfolio
    with pytest.raises(ValueError, match="scope 'asset'"):
        write_playbook_entry(conn, **_entry(scope="asset"))
    with pytest.raises(ValueError, match="scope 'asset'"):
        write_playbook_entry(conn, **_entry(asset_id=gin))


def test_a_pooled_entry_says_how_much_it_borrowed():
    """REQ-006: the number, its interval, its own n AND the borrowed weight."""
    from learning.playbook import PlaybookEntry

    entry = PlaybookEntry(
        id=1, asset_id=6, scope="asset", hypothesis="format=reel lifts x",
        posterior_prob=0.81, ci_low=0.6, ci_high=0.93, n_obs=4,
        evidence_source=EVIDENCE_SOURCE_OWN_POOLED, status="hypothesis",
        prior_pseudo_obs=20.0,
    )
    line = render_for_agent_context((entry,))
    assert "n_obs=4" in line
    assert "prior worth 20 obs from other brands" in line
    assert "HYPOTHESIS UNDER TEST" in line


# ---------------------------------------------------------------------------
# 5. The backfill door and the hierarchy audit
# ---------------------------------------------------------------------------


def test_the_backfill_writes_each_brand_once_and_the_audit_then_balances(portfolio):
    conn, gin, vip, _chess, _genres = portfolio
    # History as it stands before 037's fold: global rows only.
    update_posterior(conn, scope="global", attribute="format", value="reel",
                     successes=12, failures=8)
    assert len(audit_hierarchy(conn)) == 1  # the truth before the backfill

    written = backfill_asset_level(conn, {
        (gin, "format", "reel"): (10, 5),
        (vip, "format", "reel"): (2, 3),
        (vip, "format", "story"): (0, 0),  # no evidence -> no row
    })
    assert written == 2
    assert audit_hierarchy(conn) == ()
    assert read_posterior(conn, scope="asset", asset_id=vip,
                          attribute="format", value="story") is None

    with pytest.raises(BackfillRefused):
        backfill_asset_level(conn, {(gin, "format", "reel"): (1, 0)})


def test_the_audit_names_a_belief_whose_brands_do_not_add_up(portfolio):
    conn, gin, _vip, _chess, _genres = portfolio
    update_posterior(conn, scope="global", attribute="cta_type", value="link",
                     successes=5, failures=5)
    backfill_asset_level(conn, {(gin, "cta_type", "link"): (4, 5)})
    (gap,) = audit_hierarchy(conn)
    assert (gap.attribute, gap.value) == ("cta_type", "link")
    assert (gap.global_successes, gap.asset_successes) == (5.0, 4.0)
