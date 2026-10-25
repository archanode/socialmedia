"""
Hierarchical shrinkage (REQ-022) and the confidence signal for Phase 5's seam.

EVERY ROW IN THIS FILE IS CONSTRUCTED. Production holds zero `posteriors` rows,
zero `post_scores` rows and zero `metrics_timeseries` rows (verified 2026-09-06
and re-verified for 06-03). Nothing proven here is evidence about content, about
attributes, or about what works on any platform. It is evidence about
MECHANISM -- that the arithmetic does what REQ-022 says and refuses where it
cannot know. Every fixture below is named `constructed_*` so no later reader can
promote one of these numbers into a measurement.

What each group proves
------------------------
* SHRINKAGE: REQ-022's two verification clauses, at the requirement's OWN n=12
  example. Clause one -- a thin channel lands strictly between its raw rate and
  the pool -- is the easy half, and a shrinkage that ALWAYS pulls to the pool
  would satisfy it while destroying the requirement. Clause two is the one that
  distinguishes them: a channel with strong consistent contrary evidence stays
  within an EXACTLY COMPUTED bound of its own raw rate, and that bound is
  `(1 - w) * |raw - pool|`, asserted as an equality rather than as a tolerance
  somebody chose.
* THE FORMULA, PINNED AT THREE POINTS: `w = 0` at `n = 0`, `w = 0.5` at `n = k`,
  and monotone increasing in `n`. Three point assertions, because "it shrinks"
  is a vibe and `n/(n+k)` is a claim.
* REFUSALS: nothing at any parent scope, and the null `pooling_shrinkage_k`, are
  both named exceptions rather than a plausible-looking midpoint. The precedent
  is `strategy/correlation.py`'s `cramers_v`, which refuses a degenerate table
  instead of returning a confident `0.0`.
* PROVENANCE: a competitor-seeded parent moves WHERE the pool starts and never
  how much a thin channel trusts itself. The weight reads `n_obs` and `n_obs`
  never counts a competitor post -- that is REQ-005's boundary expressed as
  arithmetic.
* THE BANDIT: minimum own-`n_obs` across a combination's constituents,
  deterministic, blind to prior mass, and never raising on a missing row.

The shape this file tests, said out loud
-----------------------------------------
Since migration 037 the levels are brand (`scope='asset'`, keyed by
`asset_id`) and portfolio (`global`); 'channel' and 'platform' left with it.
REQ-022's "thin channel" is tested here as a thin BRAND row pooled toward the
portfolio row, which is the level this system actually has. The thin and the
strong belief are still constructed on two different attribute VALUES of one
constructed brand -- a faithful test of the MECHANISM, not of two real brands.
The leave-one-out, genre-discounted read is `tests/test_per_asset_pooling.py`.
"""

from __future__ import annotations

import math

import psycopg
import pytest

from config import settings
from config.settings import ShrinkageStrengthNotSet
from learning import posteriors as posteriors_module
from learning.posteriors import (
    PRIOR_SOURCE_COMPETITOR,
    PoolingUnmeasurable,
    PriorAlreadySeeded,
    ShrunkRate,
    confidence_signal,
    make_confidence_bandit,
    read_posterior,
    seed_prior,
    shrinkage_weight,
    shrunk_rate,
    update_posterior,
)

#: Supplied EXPLICITLY by every test in this file, and said out loud.
#:
#: `config/invariants.yaml` ships `pooling_shrinkage_k: null`, so
#: `config.settings.get_pooling_shrinkage_k` raises on the production path and
#: NO pooled number in this repository has ever been computed from the
#: invariant. 25 is the midpoint of the ~20-30 figure REQ-005's evidence
#: threshold is described with, used here as a TEST value because 06-RESEARCH's
#: A2 recommends the two rules share a number -- that recommendation is
#: `[ASSUMED]` and belongs to an operator, and nothing in this file writes it
#: anywhere.
TEST_SHRINKAGE_K = 25.0

#: The same collective statement `tests/test_calendar_allocator.py` carries
#: about the exploration floor, for the pooling number -- REWRITTEN 2026-09-19,
#: because the caveat it used to carry stopped being true that day.
#:
#: It read: "NO POOLED RATE HERE HAS EVER BEEN COMPUTED BY CODE THAT READ THE
#: INVARIANT". That was accurate while `pooling_shrinkage_k` was null -- reading
#: it raised, so every pooled number in this file came from an explicitly
#: supplied `k` and none of them proved the production resolution path worked at
#: all. The operator set k on 2026-09-19, and
#: `test_the_production_path_pools_using_the_operators_k` now computes one
#: pooled rate through the getter, which is what closes that gap.
#:
#: The distinction the rest of the file still depends on is unchanged: a test
#: that passes `k=TEST_SHRINKAGE_K` is asserting the MATHS, not ratifying the
#: operator's number, and `TEST_SHRINKAGE_K` is still a test value that nothing
#: writes anywhere.
POOLING_PROVEN_ONLY_UNDER_AN_EXPLICIT_K = (
    "EXCEPT FOR THE ONE PRODUCTION-PATH TEST, EVERY POOLED RATE HERE SUPPLIES K"
)


# ---------------------------------------------------------------------------
# Constructed-row helpers. Named so the SUMMARY's claim is checkable from here.
# ---------------------------------------------------------------------------


def constructed_brand(conn, slug="constructed-brand"):
    """
    An `assets` row for a brand-level belief to belong to (037's FK). Invented;
    idempotent per slug within a test, because `clean_b5_tables` truncates
    `assets` between tests.
    """
    row = conn.execute("SELECT id FROM assets WHERE slug = %s", (slug,)).fetchone()
    if row is not None:
        return int(row[0])
    return int(
        conn.execute(
            "INSERT INTO assets (slug, name, status) VALUES (%s, %s, 'active') "
            "RETURNING id",
            (slug, slug),
        ).fetchone()[0]
    )


def constructed_belief(
    conn, *, scope, attribute, value, successes, failures, asset_id=None
):
    """
    One `posteriors` row built from INVENTED successes and failures.

    Written through `update_posterior`, the production writer, so the row's
    `alpha`/`beta`/`n_obs` relationship is the one production would produce --
    a fixture that INSERTed directly could hold a combination the writer can
    never make, and would then prove something about a row that cannot exist.
    """
    return update_posterior(
        conn,
        scope=scope,
        attribute=attribute,
        value=value,
        successes=successes,
        failures=failures,
        asset_id=asset_id,
    )


def _with_value(monkeypatch, key, value):
    """
    Inject a value into the PARSED CACHE, never into the file.

    `tests/test_playbook_writer.py`'s helper, same rule: no test in this
    repository writes `config/invariants.yaml`. REQ-008 is why.
    """
    settings.load_invariants(refresh=True)
    patched = dict(settings.load_invariants())
    patched[key] = value
    monkeypatch.setattr(settings, "_cache", patched)


# ---------------------------------------------------------------------------
# 1. REQ-022's two verification clauses, at the requirement's own n = 12
# ---------------------------------------------------------------------------


def test_a_twelve_observation_channel_sits_strictly_between_its_rate_and_the_pool(
    clean_b5_tables,
):
    """
    REQ-022 clause one, on CONSTRUCTED rows at the requirement's own example.

    `[CITED: REQUIREMENTS.md REQ-022]` -- "a 12-observation channel's posterior
    sits between its own raw rate and the pooled rate". Twelve is the
    requirement's number, not a number this test picked.
    """
    conn = clean_b5_tables
    child = constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="hook_type",
        value="question",
        successes=11,
        failures=1,
    )
    parent = constructed_belief(
        conn,
        scope="global",
        attribute="hook_type",
        value="question",
        successes=9,
        failures=91,
    )
    assert child.n_obs == 12

    result = shrunk_rate(
        conn,
        attribute="hook_type",
        value="question",
        scope="asset",
        asset_id=constructed_brand(conn),
        parent_scope="global",
        k=TEST_SHRINKAGE_K,
    )

    assert isinstance(result, ShrunkRate)
    low, high = sorted((parent.mean, child.mean))
    assert low < result.shrunk < high, (
        f"the shrunk rate left the interval its two inputs bound: "
        f"raw={child.mean}, pool={parent.mean}, shrunk={result.shrunk}"
    )
    # And it is nearer the POOL than its own rate, because 12 is far below k --
    # the direction clause one implies but does not say.
    assert abs(result.shrunk - parent.mean) < abs(result.shrunk - child.mean)


def test_a_channel_with_strong_contrary_evidence_is_not_shrunk_to_the_pool(
    clean_b5_tables,
):
    """
    REQ-022 clause TWO -- the clause a pool-hugging implementation would fail.

    A shrinkage that always pulled toward the pool passes clause one and
    destroys the requirement's whole point, so the assertion here is not "it
    moved less": it is the EXACT displacement, `(1 - w) * |raw - pool|`, and the
    fact that the result stays on its own side of the midpoint. An
    implementation that ignored `n` cannot satisfy both.

    The channel's evidence is CONSTRUCTED and INTERNALLY CONSISTENT: 180
    successes in 200 invented observations, against a pool built from 9 in 100.
    """
    conn = clean_b5_tables
    child = constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="hook_type",
        value="statement",
        successes=180,
        failures=20,
    )
    parent = constructed_belief(
        conn,
        scope="global",
        attribute="hook_type",
        value="statement",
        successes=9,
        failures=91,
    )
    assert child.n_obs == 200

    result = shrunk_rate(
        conn,
        attribute="hook_type",
        value="statement",
        scope="asset",
        asset_id=constructed_brand(conn),
        parent_scope="global",
        k=TEST_SHRINKAGE_K,
    )

    weight = 200.0 / (200.0 + TEST_SHRINKAGE_K)
    displacement = (1.0 - weight) * abs(child.mean - parent.mean)
    assert result.weight == pytest.approx(weight)
    assert abs(result.shrunk - child.mean) == pytest.approx(displacement)
    # Stated tolerance, DERIVED rather than chosen: at n = 8k the channel keeps
    # at least eight ninths of the gap it opened against the pool.
    assert abs(result.shrunk - child.mean) < abs(result.shrunk - parent.mean) / 5.0
    assert result.shrunk > (child.mean + parent.mean) / 2.0, (
        "a channel with 200 consistent observations was pulled past the "
        "midpoint toward a pool built from 100 -- that is shrinkage that "
        "ignores n"
    )


def test_the_thin_and_the_strong_channel_differ_in_the_direction_req_022_names(
    clean_b5_tables,
):
    """
    Both clauses in ONE comparison, which is the property, not two facts.

    Same pool, same raw rate, same k -- only `n` differs. If the two shrunk
    rates come out equal, `n` is not in the formula at all, and both clause
    tests above could still pass under an implementation that returned a fixed
    blend.
    """
    conn = clean_b5_tables
    for value, successes, failures in (
        # 12/14 = 0.857 and 166/194 = 0.856 -- the same rate, 16x the evidence.
        ("thin", 11, 1),
        ("strong", 165, 27),
    ):
        constructed_belief(
            conn,
            scope="asset",
            asset_id=constructed_brand(conn),
            attribute="hook_type",
            value=value,
            successes=successes,
            failures=failures,
        )
        constructed_belief(
            conn,
            scope="global",
            attribute="hook_type",
            value=value,
            successes=9,
            failures=91,
        )

    thin = shrunk_rate(
        conn,
        attribute="hook_type",
        value="thin",
        scope="asset",
        asset_id=constructed_brand(conn),
        parent_scope="global",
        k=TEST_SHRINKAGE_K,
    )
    strong = shrunk_rate(
        conn,
        attribute="hook_type",
        value="strong",
        scope="asset",
        asset_id=constructed_brand(conn),
        parent_scope="global",
        k=TEST_SHRINKAGE_K,
    )

    # The two raw rates are within a hair of each other by construction ...
    assert thin.raw_rate == pytest.approx(strong.raw_rate, abs=0.02)
    # ... and the pooled rate is identical ...
    assert thin.pooled_rate == pytest.approx(strong.pooled_rate)
    # ... so any difference in the shrunk rate is `n` and nothing else.
    assert strong.shrunk > thin.shrunk
    assert strong.weight > thin.weight


# ---------------------------------------------------------------------------
# 2. The formula, pinned at three points rather than described
# ---------------------------------------------------------------------------


def test_a_channel_with_no_own_observations_is_exactly_the_pool(clean_b5_tables):
    """`w = 0` at `n = 0`: the correct behaviour, and the first pinned point."""
    conn = clean_b5_tables
    # A brand row with no own posts: Beta(1,1), n = 0. Since 037 a brand row
    # cannot carry a seeded prior, so its raw rate is the uninformative 0.5.
    constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="format",
        value="b_roll",
        successes=0,
        failures=0,
    )
    parent = constructed_belief(
        conn,
        scope="global",
        attribute="format",
        value="b_roll",
        successes=9,
        failures=91,
    )

    result = shrunk_rate(
        conn,
        attribute="format",
        value="b_roll",
        scope="asset",
        asset_id=constructed_brand(conn),
        parent_scope="global",
        k=TEST_SHRINKAGE_K,
    )
    assert result.raw_n_obs == 0
    assert result.weight == 0.0
    assert result.shrunk == pytest.approx(parent.mean)
    assert result.shrunk != pytest.approx(result.raw_rate), (
        "this test proves nothing unless the seeded raw rate differs from the "
        "pool it was replaced by"
    )


def test_at_n_equal_to_k_the_shrunk_rate_is_the_exact_midpoint(clean_b5_tables):
    """`w = 0.5` at `n = k`: the second pinned point, and the one an inverted
    weight (`k/(n+k)`) also satisfies -- which is why the other two exist."""
    conn = clean_b5_tables
    k = 12.0
    child = constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="cta_type",
        value="follow",
        successes=11,
        failures=1,
    )
    parent = constructed_belief(
        conn,
        scope="global",
        attribute="cta_type",
        value="follow",
        successes=9,
        failures=91,
    )
    assert child.n_obs == int(k)

    result = shrunk_rate(
        conn,
        attribute="cta_type",
        value="follow",
        scope="asset",
        asset_id=constructed_brand(conn),
        parent_scope="global",
        k=k,
    )
    assert result.weight == pytest.approx(0.5)
    assert result.shrunk == pytest.approx((child.mean + parent.mean) / 2.0)


@pytest.mark.parametrize("k", [1.0, 12.0, 25.0, 100.0])
def test_the_weight_is_strictly_monotone_in_n(k):
    """
    The third pinned point, and the one an inverted weight fails outright.

    Pure arithmetic, no database: this is the citable formula and it should be
    checkable without constructing a row.
    """
    weights = [shrinkage_weight(n, k) for n in (0, 1, 2, 5, 12, 25, 100, 1000)]
    assert weights[0] == 0.0
    assert all(
        later > earlier for earlier, later in zip(weights, weights[1:])
    ), f"w(n) is not increasing in n at k={k}: {weights}"
    assert all(0.0 <= w < 1.0 for w in weights)
    assert shrinkage_weight(k, k) == pytest.approx(0.5)


def test_the_weight_refuses_a_negative_n_or_a_k_below_one():
    """A k below 1 weights the parent less than a single observation of our own."""
    with pytest.raises(ValueError, match="non-negative"):
        shrinkage_weight(-1, 25.0)
    for bad in (0.0, 0.5, -3.0, float("nan"), float("inf")):
        with pytest.raises(ValueError, match="pooling_shrinkage_k"):
            shrinkage_weight(10, bad)


# ---------------------------------------------------------------------------
# 3. The refusals -- degenerate input and the unset governance number
# ---------------------------------------------------------------------------


def test_pooling_with_nothing_at_any_parent_scope_refuses_by_name(clean_b5_tables):
    """
    `cramers_v`'s precedent: refuse, never a plausible-looking midpoint.

    A `0.5` here would be indistinguishable from a real pooled rate of one half,
    and it would be the number every thin belief in the system inherited.
    """
    conn = clean_b5_tables
    constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="hook_type",
        value="stat",
        successes=6,
        failures=6,
    )

    with pytest.raises(PoolingUnmeasurable) as refusal:
        shrunk_rate(
            conn,
            attribute="hook_type",
            value="stat",
            scope="asset",
            asset_id=constructed_brand(conn),
            k=TEST_SHRINKAGE_K,
        )
    message = str(refusal.value)
    assert "asset" in message, "the refusal must name the scope that asked"
    assert "global" in message, (
        "the refusal must name the scopes it looked at, or nobody can tell a "
        "missing parent from a misspelled attribute"
    )


def test_pooling_a_child_that_does_not_exist_refuses_by_name(clean_b5_tables):
    conn = clean_b5_tables
    constructed_belief(
        conn,
        scope="global",
        attribute="hook_type",
        value="stat",
        successes=6,
        failures=6,
    )
    with pytest.raises(PoolingUnmeasurable) as refusal:
        shrunk_rate(
            conn,
            attribute="hook_type",
            value="stat",
            scope="asset",
            asset_id=constructed_brand(conn),
            parent_scope="global",
            k=TEST_SHRINKAGE_K,
        )
    assert "no belief" in str(refusal.value)


def test_pooling_refuses_when_neither_side_holds_one_own_observation(
    clean_b5_tables,
):
    """
    06-RESEARCH's degenerate case: `n_channel = 0, n_pool = 0`.

    Both rows exist and both are pure prior. There is nothing to shrink TOWARD,
    only one invented belief pulled toward another, and returning a number here
    would be the laundering CLAUDE.md names as this project's worst failure --
    reached through arithmetic rather than through prose.
    """
    conn = clean_b5_tables
    constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="topic_cluster",
        value="howto",
        successes=0,
        failures=0,
    )
    seed_prior(
        conn,
        scope="global",
        attribute="topic_cluster",
        value="howto",
        alpha0=2.0,
        beta0=6.0,
        source="uninformative",
    )
    with pytest.raises(PoolingUnmeasurable) as refusal:
        shrunk_rate(
            conn,
            attribute="topic_cluster",
            value="howto",
            scope="asset",
            asset_id=constructed_brand(conn),
            parent_scope="global",
            k=TEST_SHRINKAGE_K,
        )
    assert "n_obs" in str(refusal.value)


def test_the_production_path_refuses_while_pooling_shrinkage_k_is_null(
    clean_b5_tables, monkeypatch
):
    """
    No explicit `k` means the invariant, and the invariant is null.

    `POOLING_PROVEN_ONLY_UNDER_AN_EXPLICIT_K` is what every other test in this
    file means: none of them read the governance number, because reading it
    raises.
    """
    conn = clean_b5_tables
    constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="hook_type",
        value="question",
        successes=11,
        failures=1,
    )
    constructed_belief(
        conn,
        scope="global",
        attribute="hook_type",
        value="question",
        successes=9,
        failures=91,
    )

    # The unset state, injected. This used to assert the file still held a null
    # and refuse to run otherwise -- a tripwire that fired correctly on
    # 2026-09-19 and told the next reader exactly what to do about it:
    # "run one pooled rate with no explicit k and rewrite
    # POOLING_PROVEN_ONLY_UNDER_AN_EXPLICIT_K rather than leaving a stale
    # caveat." Both halves done; the companion test below is the pooled rate.
    patched = dict(settings.load_invariants())
    patched["pooling_shrinkage_k"] = None
    monkeypatch.setattr(settings, "_cache", patched)

    with pytest.raises(ShrinkageStrengthNotSet) as refusal:
        shrunk_rate(
            conn, attribute="hook_type", value="question", scope="asset", asset_id=constructed_brand(conn)
        )
    assert "pooling_shrinkage_k" in str(refusal.value)


def test_the_production_path_pools_using_the_operators_k(clean_b5_tables):
    """
    ONE POOLED RATE COMPUTED BY CODE THAT READ THE INVARIANT. The gap the old
    caveat named, closed the day it became closeable.

    Every other pooled number in this file is computed under an explicitly
    supplied `k`, which proves the MATHS and says nothing about whether
    `shrunk_rate` resolves the governance number correctly when no `k` is given.
    While the key was null that could not be tested at all -- the path raised.
    The operator set it on 2026-09-19, so this calls the production path with no
    `k` and asserts it produces a rate that is actually SHRUNK: strictly between
    the channel's own noisy rate and the global one it is pulled toward.

    The operator's VALUE is not asserted. A different k moves the number and
    must not move this test; what is asserted is that a number was read and
    used, which is the property the caveat was about.
    """
    conn = clean_b5_tables
    constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="hook_type",
        value="question",
        successes=11,
        failures=1,
    )
    constructed_belief(
        conn,
        scope="global",
        attribute="hook_type",
        value="question",
        successes=9,
        failures=91,
    )

    settings.load_invariants(refresh=True)
    if settings.load_invariants().get("pooling_shrinkage_k") is None:
        pytest.skip("pooling_shrinkage_k is unset; the refusal test covers it")

    result = shrunk_rate(
        conn, attribute="hook_type", value="question", scope="asset", asset_id=constructed_brand(conn)
    )
    # `ShrunkRate`, not a bare float -- deliberately, so a pooled number cannot
    # be separated from what produced it. `raw_rate` is the channel's own view
    # (~0.92 here), `pooled_rate` the global one it is pulled toward (~0.09),
    # and `shrunk` the answer.
    assert result.k == settings.get_pooling_shrinkage_k(), (
        "the production path must resolve k through the getter, not invent one"
    )
    # Strictly BETWEEN the two, which is what shrinkage means: at the endpoints
    # the number would be ignoring one input or the other entirely.
    assert result.pooled_rate < result.shrunk < result.raw_rate, result


def test_a_set_k_would_be_read_from_the_invariant(clean_b5_tables, monkeypatch):
    """
    The getter is genuinely the resolution point, proven by injecting a value.

    Without this, the refusal test above would also pass if `shrunk_rate`
    ignored the invariant and raised for some unrelated reason.
    """
    conn = clean_b5_tables
    constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="hook_type",
        value="question",
        successes=11,
        failures=1,
    )
    constructed_belief(
        conn,
        scope="global",
        attribute="hook_type",
        value="question",
        successes=9,
        failures=91,
    )
    _with_value(monkeypatch, "pooling_shrinkage_k", TEST_SHRINKAGE_K)

    from_invariant = shrunk_rate(
        conn, attribute="hook_type", value="question", scope="asset", asset_id=constructed_brand(conn)
    )
    explicit = shrunk_rate(
        conn,
        attribute="hook_type",
        value="question",
        scope="asset",
        asset_id=constructed_brand(conn),
        k=TEST_SHRINKAGE_K,
    )
    assert from_invariant.k == TEST_SHRINKAGE_K
    assert from_invariant.shrunk == pytest.approx(explicit.shrunk)


def test_the_hierarchy_holds_exactly_the_scopes_the_check_allows():
    """
    `SCOPE_CHAIN` is `POSTERIOR_SCOPES` in containment order, and must stay so.

    A scope added to migration 002's CHECK but not to the chain is a level
    nothing ever pools toward -- present in the vocabulary, invisible to the
    walk, and impossible to notice from either list alone.
    """
    from learning.posteriors import POSTERIOR_SCOPES, SCOPE_CHAIN

    assert set(SCOPE_CHAIN) == set(POSTERIOR_SCOPES)
    assert SCOPE_CHAIN == ("asset", "global"), (
        "narrowest first: the walk goes upward from index 0"
    )


def test_the_parent_scope_must_be_above_the_child(clean_b5_tables):
    conn = clean_b5_tables
    with pytest.raises(ValueError, match="above"):
        shrunk_rate(
            conn,
            attribute="hook_type",
            value="question",
            scope="global",
            parent_scope="asset",
            k=TEST_SHRINKAGE_K,
        )


def test_a_brand_belief_pools_toward_the_portfolio_row(clean_b5_tables):
    """brand -> portfolio: the parent read carries no brand key."""
    conn = clean_b5_tables
    constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="length_bucket",
        value="short",
        successes=11,
        failures=1,
    )
    parent = constructed_belief(
        conn,
        scope="global",
        attribute="length_bucket",
        value="short",
        successes=9,
        failures=91,
    )
    result = shrunk_rate(
        conn,
        attribute="length_bucket",
        value="short",
        scope="asset",
        asset_id=constructed_brand(conn),
        k=TEST_SHRINKAGE_K,
    )
    assert result.parent_scope == "global"
    assert result.pooled_rate == pytest.approx(parent.mean)


def test_another_brands_row_is_never_the_parent(clean_b5_tables):
    """
    Two brands hold the same belief; the parent is the portfolio row, not the
    sibling. Pooling SIDEWAYS is what `_parent_candidates` exists to refuse.
    """
    conn = clean_b5_tables
    constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="length_bucket",
        value="medium",
        successes=11,
        failures=1,
    )
    constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn, "constructed-sibling"),
        attribute="length_bucket",
        value="medium",
        successes=40,
        failures=60,
    )
    portfolio = constructed_belief(
        conn,
        scope="global",
        attribute="length_bucket",
        value="medium",
        successes=9,
        failures=91,
    )
    result = shrunk_rate(
        conn,
        attribute="length_bucket",
        value="medium",
        scope="asset",
        asset_id=constructed_brand(conn),
        k=TEST_SHRINKAGE_K,
    )
    assert result.parent_scope == "global"
    assert result.pooled_rate == pytest.approx(portfolio.mean)
    assert result.raw_n_obs == 12


def test_a_scope_and_a_brand_key_must_agree(clean_b5_tables):
    """037's key shape, refused in Python before any query can match nothing."""
    conn = clean_b5_tables
    with pytest.raises(ValueError, match="belongs to no brand"):
        read_posterior(
            conn, scope="global", attribute="a", value="b", asset_id=1
        )
    with pytest.raises(ValueError, match="belongs to no brand"):
        update_posterior(
            conn, scope="asset", attribute="a", value="b", successes=1, failures=0
        )


# ---------------------------------------------------------------------------
# 4. Provenance: a competitor seed moves the pool, never the child's trust
# ---------------------------------------------------------------------------


def test_a_competitor_seeded_parent_starts_the_pool_and_nothing_else(
    clean_b5_tables, monkeypatch
):
    """
    REQ-005's boundary as arithmetic, on the pooling path.

    The competitor seed is written with `competitor_prior_weight` supplied
    EXPLICITLY -- the key ships null and refuses every competitor seed today, so
    a test that let it default would be testing a path production cannot reach.

    Two facts, and the second is the one that matters: the seed changes the
    POOLED rate (it is the pool's starting belief, 06-RESEARCH A3), and it
    leaves the child's weight bit-identical, because the weight reads `n_obs`
    and `n_obs` never counts a competitor post.
    """
    conn = clean_b5_tables
    _with_value(monkeypatch, "competitor_prior_weight", 30.0)

    constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="hook_type",
        value="question",
        successes=11,
        failures=1,
    )
    constructed_belief(
        conn,
        scope="asset",
        asset_id=constructed_brand(conn),
        attribute="hook_type",
        value="stat",
        successes=11,
        failures=1,
    )
    # An uninformative parent for one, a competitor-seeded parent for the other.
    plain_parent = constructed_belief(
        conn,
        scope="global",
        attribute="hook_type",
        value="question",
        successes=9,
        failures=91,
    )
    seeded_parent = seed_prior(
        conn,
        scope="global",
        attribute="hook_type",
        value="stat",
        alpha0=25.0,
        beta0=5.0,
        source=PRIOR_SOURCE_COMPETITOR,
    )
    assert seeded_parent.is_competitor_seeded
    assert seeded_parent.n_obs == 0
    # The seeded parent must have some own evidence too, or the pair has nothing
    # to shrink toward and the refusal fires instead of the property.
    seeded_parent = update_posterior(
        conn,
        scope="global",
        attribute="hook_type",
        value="stat",
        successes=9,
        failures=91,
    )

    plain = shrunk_rate(
        conn,
        attribute="hook_type",
        value="question",
        scope="asset",
        asset_id=constructed_brand(conn),
        parent_scope="global",
        k=TEST_SHRINKAGE_K,
    )
    seeded = shrunk_rate(
        conn,
        attribute="hook_type",
        value="stat",
        scope="asset",
        asset_id=constructed_brand(conn),
        parent_scope="global",
        k=TEST_SHRINKAGE_K,
    )

    assert plain.pooled_rate != pytest.approx(seeded.pooled_rate), (
        "the competitor seed did not move the pool's starting belief at all, "
        "so this test is not exercising the path it names"
    )
    assert seeded.pooled_rate > plain.pooled_rate
    # THE CLAUSE THAT MATTERS: identical weight. The seed says nothing about how
    # much a thin channel may trust itself.
    assert seeded.weight == plain.weight
    assert seeded.raw_n_obs == plain.raw_n_obs == 12


def test_seeding_a_competitor_prior_still_leaves_n_obs_at_zero(
    clean_b5_tables, monkeypatch
):
    """
    The one-way door, re-asserted from the pooling side (06-01 owns the rest).

    Restated here because 06-03 is the plan that gives competitor evidence a
    consumer: if seeding ever incremented `n_obs`, the shrinkage weight above
    would start trusting a channel for posts somebody else made.
    """
    conn = clean_b5_tables
    _with_value(monkeypatch, "competitor_prior_weight", 30.0)
    record = seed_prior(
        conn,
        scope="global",
        attribute="format",
        value="talking_head",
        alpha0=20.0,
        beta0=4.0,
        source=PRIOR_SOURCE_COMPETITOR,
    )
    assert record.n_obs == 0
    assert read_posterior(
        conn, scope="global", attribute="format", value="talking_head"
    ).n_obs == 0
    assert shrinkage_weight(record.n_obs, TEST_SHRINKAGE_K) == 0.0


def test_no_second_construction_route_for_a_competitor_prior_exists():
    """
    `seed_prior` is the ONLY way a competitor-sourced belief enters.

    06-01 built the one-way door and 06-02 built the gate that reads own
    evidence only; the failure mode this plan could introduce is a THIRD route
    -- a helper that writes `prior_source='competitor'` from somewhere else. The
    module's public surface is asserted, so a new constructor is a deliberate
    edit here.
    """
    exported = set(posteriors_module.__all__)
    writers = {
        name
        for name in exported
        if name in {"seed_prior", "update_posterior", "backfill_asset_level"}
    }
    # 037 added `backfill_asset_level`, a third WRITER but not a third route for
    # competitor evidence: it writes brand rows only, and 037's
    # `posteriors_asset_rows_uninformative` CHECK refuses any brand row that is
    # not Beta(1,1)-uninformative -- asserted in tests/test_per_asset_pooling.py.
    assert writers == {"seed_prior", "update_posterior", "backfill_asset_level"}
    assert exported == {
        "BackfillRefused",
        "HierarchyBroken",
        "HierarchyDiscrepancy",
        "PooledPosterior",
        "PriorScopeRefused",
        "PRIOR_SOURCE_PORTFOLIO",
        "asset_belief_keys",
        "audit_hierarchy",
        "backfill_asset_level",
        "read_pooled_posterior",
        "PRIOR_SOURCES",
        "PRIOR_SOURCE_COMPETITOR",
        "PRIOR_SOURCE_UNINFORMATIVE",
        "POSTERIOR_SCOPES",
        "SCOPE_CHAIN",
        "PoolingUnmeasurable",
        "PosteriorRecord",
        "PriorAlreadySeeded",
        "PriorTooStrong",
        "ShrunkRate",
        "confidence_signal",
        "credible_interval",
        "make_confidence_bandit",
        "read_posterior",
        "seed_prior",
        "shrinkage_weight",
        "shrunk_rate",
        "update_posterior",
    }, (
        "learning/posteriors.py's public surface changed. A new export that "
        "writes prior_source='competitor' is a SECOND construction route for "
        "third-party evidence and re-opens the confound 06-RESEARCH A3 contains "
        "at exactly one point."
    )


# ---------------------------------------------------------------------------
# 5. The confidence signal and the bandit callable
# ---------------------------------------------------------------------------


COMBINATION = {
    "hook_type": "question",
    "format": "b_roll",
    "topic_cluster": "howto",
}


def test_the_signal_is_the_minimum_own_n_obs_across_the_constituents(
    clean_b5_tables,
):
    """
    A combination is only as confident as its LEAST-evidenced attribute.

    06-RESEARCH A5's recommendation, and the conservative reading given
    REQ-005's per-attribute framing. A mean would let one heavily-evidenced
    attribute carry two attributes nobody has data on.
    """
    conn = clean_b5_tables
    for value, successes, failures in (
        ("question", 90, 10),
        ("b_roll", 40, 10),
        ("howto", 3, 4),
    ):
        attribute = {
            "question": "hook_type",
            "b_roll": "format",
            "howto": "topic_cluster",
        }[value]
        constructed_belief(
            conn,
            scope="global",
            attribute=attribute,
            value=value,
            successes=successes,
            failures=failures,
        )

    signal = confidence_signal(conn, COMBINATION)
    assert signal == 7.0, (
        "the signal must be the minimum (7), not the mean (52.3) and not the "
        "maximum (100)"
    )


def test_a_combination_with_no_belief_at_all_scores_zero(clean_b5_tables):
    """
    Today's reality: `posteriors` is empty, so every combination scores 0.0.

    Zero is LEAST confident, so an unlearned combination explores first -- which
    is the correct behaviour, not a fallback. And it is a number rather than an
    exception, so the allocator's all-or-nothing decline path stays reserved for
    genuine faults.
    """
    conn = clean_b5_tables
    assert confidence_signal(conn, COMBINATION) == 0.0
    assert confidence_signal(conn, {}) == 0.0


def test_one_missing_constituent_pulls_the_whole_combination_to_zero(
    clean_b5_tables,
):
    conn = clean_b5_tables
    constructed_belief(
        conn,
        scope="global",
        attribute="hook_type",
        value="question",
        successes=90,
        failures=10,
    )
    constructed_belief(
        conn,
        scope="global",
        attribute="format",
        value="b_roll",
        successes=40,
        failures=10,
    )
    # `topic_cluster=howto` has no row at all.
    assert confidence_signal(conn, COMBINATION) == 0.0


def test_the_signal_ignores_prior_mass_entirely(clean_b5_tables, monkeypatch):
    """
    A confident competitor seed must not make a combination READ as evidenced.

    This is threat T-06-11 on the confidence path: `alpha`/`beta` carry the
    seed's pseudo-observations, `n_obs` does not, and the signal reads `n_obs`.
    """
    conn = clean_b5_tables
    _with_value(monkeypatch, "competitor_prior_weight", 30.0)
    for attribute, value in (
        ("hook_type", "question"),
        ("format", "b_roll"),
        ("topic_cluster", "howto"),
    ):
        seed_prior(
            conn,
            scope="global",
            attribute=attribute,
            value=value,
            alpha0=25.0,
            beta0=5.0,
            source=PRIOR_SOURCE_COMPETITOR,
        )
    rows = [
        read_posterior(conn, scope="global", attribute=a, value=v)
        for a, v in (
            ("hook_type", "question"),
            ("format", "b_roll"),
            ("topic_cluster", "howto"),
        )
    ]
    assert all(r.alpha + r.beta > 20 for r in rows), "the seeds are not heavy"

    assert confidence_signal(conn, COMBINATION) == 0.0, (
        "a combination whose every attribute is competitor-seeded and has zero "
        "own observations read as confident"
    )


def test_the_signal_is_deterministic_finite_and_never_a_bool(clean_b5_tables):
    """
    The seam's contract, checked as a type as well as a value.

    `_rank_by_confidence` rejects a bool explicitly (`True` is an `int` in
    Python and would sort as 1), so this is the assertion that keeps a future
    "return whether we have data" refactor out of the seam.
    """
    conn = clean_b5_tables
    constructed_belief(
        conn,
        scope="global",
        attribute="hook_type",
        value="question",
        successes=5,
        failures=5,
    )
    first = confidence_signal(conn, COMBINATION)
    second = confidence_signal(conn, dict(COMBINATION))
    assert first == second
    assert isinstance(first, float)
    assert not isinstance(first, bool)
    assert math.isfinite(first)


def test_two_independent_bandits_agree_on_unchanged_rows(clean_b5_tables):
    """
    Determinism across INSTANCES, so the per-run cache cannot fake it.

    A single bandit answering from its own cache would pass a repeat-call test
    while the underlying read was nondeterministic.
    """
    conn = clean_b5_tables
    for attribute, value, successes in (
        ("hook_type", "question", 9),
        ("format", "b_roll", 30),
        ("topic_cluster", "howto", 4),
    ):
        constructed_belief(
            conn,
            scope="global",
            attribute=attribute,
            value=value,
            successes=successes,
            failures=1,
        )
    one = make_confidence_bandit(conn)
    two = make_confidence_bandit(conn)
    assert one(COMBINATION) == two(COMBINATION) == 5.0


def test_the_bandit_never_raises_on_missing_data(clean_b5_tables):
    """
    The empty database is the NORMAL case today, not a fault.

    If the bandit raised here, `_rank_by_confidence` would swallow it and
    decline -- and the decline would be indistinguishable from a real outage.
    """
    conn = clean_b5_tables
    bandit = make_confidence_bandit(conn)
    for combination in (COMBINATION, {}, {"nonexistent_attribute": "nope"}):
        value = bandit(combination)
        assert value == 0.0
        assert isinstance(value, float)
        assert not isinstance(value, bool)
    assert bandit.calls == 3
    assert bandit.outcome == "declined"


def test_the_bandit_reports_ranked_only_when_it_could_discriminate(
    clean_b5_tables,
):
    """
    "Ranked" means the scores DIFFERED, not merely that the bandit answered.

    An all-zero week is design order wearing a bandit's name, and reporting it
    as `ranked` would be the repudiation threat T-06-13 names.
    """
    conn = clean_b5_tables
    constructed_belief(
        conn,
        scope="global",
        attribute="hook_type",
        value="question",
        successes=9,
        failures=1,
    )
    constructed_belief(
        conn,
        scope="global",
        attribute="format",
        value="b_roll",
        successes=30,
        failures=1,
    )
    constructed_belief(
        conn,
        scope="global",
        attribute="topic_cluster",
        value="howto",
        successes=4,
        failures=1,
    )
    constructed_belief(
        conn,
        scope="global",
        attribute="topic_cluster",
        value="behind_the_scenes",
        successes=40,
        failures=1,
    )

    bandit = make_confidence_bandit(conn)
    assert bandit.outcome == "not_consulted"
    assert bandit(COMBINATION) == 5.0
    assert bandit.outcome == "declined", "one score cannot rank anything"
    other = dict(COMBINATION, topic_cluster="behind_the_scenes")
    assert bandit(other) == 10.0
    assert bandit.outcome == "ranked"
    assert bandit.posteriors_found > 0


# ---------------------------------------------------------------------------
# 8. The natural key: one row per belief, enforced by the DATABASE
# ---------------------------------------------------------------------------
#
# 06-REVIEW CR-05. `update_posterior` justified having no `ON CONFLICT` clause
# on the grounds that `posteriors` had no unique constraint, and closed the gap
# with `SELECT ... FOR UPDATE` inside a transaction. `FOR UPDATE` takes ROW
# locks, and on the insert path there is no row to lock -- so at READ COMMITTED
# two callers both see nothing and both INSERT. Two rows for one belief, after
# which every read picks one of them and half the system's evidence about that
# attribute disappears SILENTLY, because `own_evidence`'s provenance audit
# passes on whichever row it happens to get.
#
# EVERY TEST BELOW HAS TO DEFEAT THE OLD CODE, and driving the writers twice
# does not: the second call finds the row and updates it, green under both
# versions. So they attack the one moment that matters -- the row appearing
# BETWEEN our SELECT and our INSERT -- either at the database directly or
# through a connection whose belief SELECT reports nothing, which is exactly
# what a concurrent caller observes at READ COMMITTED.


POSTERIOR_KEY = dict(scope="global", attribute="hook_type", value="question")


def posterior_row_count(conn, key: dict) -> int:
    return int(
        conn.execute(
            "SELECT count(*) FROM posteriors "
            " WHERE scope = %s AND attribute = %s AND value = %s",
            (key["scope"], key["attribute"], key["value"]),
        ).fetchone()[0]
    )


class _NoRow:
    def fetchone(self):
        return None


class BlindToTheWinner:
    """
    A connection whose `FOR UPDATE` belief read returns nothing.

    NOT a fake database -- every other statement goes to the real one. This
    simulates the ONE observation a concurrent caller makes at READ COMMITTED:
    the row was not there when I looked, and it is there by the time I write.
    """

    def __init__(self, inner):
        self._inner = inner

    def execute(self, sql, params=None):
        if "FOR UPDATE" in sql and "FROM posteriors" in sql:
            return _NoRow()
        if params is None:
            return self._inner.execute(sql)
        return self._inner.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._inner, name)


def test_the_belief_key_is_unique_in_the_database_not_only_in_the_writer(
    clean_b5_tables,
):
    """
    The duplicate is attempted AT THE DATABASE, because that is what has to fail.

    Application code cannot prevent this and the previous version's docstring
    said as much while claiming a transaction would do instead. Migration 015's
    unique index is the only thing that makes a second row impossible.
    """
    conn = clean_b5_tables
    update_posterior(conn, **POSTERIOR_KEY, successes=3, failures=1)
    assert posterior_row_count(conn, POSTERIOR_KEY) == 1

    with pytest.raises(psycopg.errors.UniqueViolation):
        conn.execute(
            "INSERT INTO posteriors (scope, attribute, value, alpha, beta, n_obs) "
            "VALUES (%s, %s, %s, 1, 1, 0)",
            (
                POSTERIOR_KEY["scope"],
                POSTERIOR_KEY["attribute"],
                POSTERIOR_KEY["value"],
            ),
        )


def test_a_racing_insert_folds_its_evidence_in_rather_than_dropping_it(
    clean_b5_tables,
):
    """
    The loser of the insert race ADDS its observations. It does not overwrite.

    `ON CONFLICT DO UPDATE SET alpha = posteriors.alpha + %s`, and NOT
    `excluded.alpha`. The difference is the whole correctness of the branch:
    `excluded` holds `1 + successes`, so using it would replace the winner's
    accumulated mass with this caller's and discard any seeded prior underneath
    it. `DO NOTHING` would discard OUR evidence instead. The seeded competitor
    prior on the constructed row is there so a clobber is visible in
    `prior_alpha` as well as in `alpha`.
    """
    conn = clean_b5_tables
    conn.execute(
        "INSERT INTO posteriors (scope, attribute, value, alpha, beta, n_obs, "
        "prior_source, prior_alpha, prior_beta) "
        "VALUES (%s, %s, %s, 8.0, 3.0, 5, 'competitor', 4.0, 2.0)",
        (
            POSTERIOR_KEY["scope"],
            POSTERIOR_KEY["attribute"],
            POSTERIOR_KEY["value"],
        ),
    )

    record = update_posterior(
        BlindToTheWinner(conn), **POSTERIOR_KEY, successes=2, failures=1
    )

    assert posterior_row_count(conn, POSTERIOR_KEY) == 1, "the race duplicated the row"
    assert record.alpha == 10.0, "our 2 successes must be ADDED to their 8"
    assert record.beta == 4.0
    assert record.n_obs == 8
    assert record.prior_source == PRIOR_SOURCE_COMPETITOR
    assert (record.prior_alpha, record.prior_beta) == (4.0, 2.0), (
        "the seeded prior was overwritten -- `excluded.*` was used where "
        "`posteriors.*` was meant"
    )


def test_the_one_way_seed_door_is_shut_by_the_database(clean_b5_tables, monkeypatch):
    """
    `seed_prior`'s refusal survives a caller that cannot see the existing row.

    The refusal used to be a Python `if` over a read that locks nothing when the
    row is absent, so two concurrent seeders both saw `None` and both inserted:
    the same competitor evidence folded in twice, with nothing on either row
    recording it. CLAUDE.md's named worst failure, arriving through the one
    mechanism built to contain it.
    """
    conn = clean_b5_tables
    monkeypatch.setattr(settings, "get_competitor_prior_weight", lambda: 25.0)
    monkeypatch.setattr(posteriors_module, "get_competitor_prior_weight", lambda: 25.0)

    first = seed_prior(
        conn, **POSTERIOR_KEY, alpha0=4.0, beta0=2.0, source=PRIOR_SOURCE_COMPETITOR
    )
    assert first.n_obs == 0

    with pytest.raises(PriorAlreadySeeded) as caught:
        seed_prior(
            BlindToTheWinner(conn),
            **POSTERIOR_KEY,
            alpha0=4.0,
            beta0=2.0,
            source=PRIOR_SOURCE_COMPETITOR,
        )
    # The refusal names what is ON THE ROW, not what was refused.
    assert "competitor" in str(caught.value)
    assert posterior_row_count(conn, POSTERIOR_KEY) == 1
    still = read_posterior(conn, **POSTERIOR_KEY)
    assert (still.alpha, still.beta) == (4.0, 2.0), (
        "the second seed blended third-party evidence in twice"
    )
