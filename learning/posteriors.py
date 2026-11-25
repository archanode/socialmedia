"""
The ONLY module that writes `posteriors`, and the ONLY one that READS its
statistical columns.

Two rules, not one, and the second is the unusual half
-------------------------------------------------------
`learning/scorecards.py` established the single-WRITER discipline for REQ-007
and said, correctly for that requirement, that "reading either table is legal
everywhere... a rule that forbade reading is a rule that gets routed around."
That precedent does NOT transfer here, and the full argument lives in
`tests/test_playbook_writer.py`'s module docstring rather than being restated in
each module it binds. The short version: REQ-007 restricts WHO WRITES, so open
reads cost nothing. REQ-006 restricts HOW A BELIEF MAY BE READ -- "no code path
may read a playbook entry as a boolean" -- and a typed accessor that nothing is
forced to use guarantees nothing at all. `alpha`, `beta`, `n_obs`,
`prior_source`, `prior_alpha` and `prior_beta` therefore leave this module only
inside `PosteriorRecord`.

Counting `SELECT count(*) FROM posteriors` and reading `id` stay legal
everywhere: neither can misread a belief, and 06-04's rollback proof counts both
governance tables.

What `n_obs` counts, and what it must never count
---------------------------------------------------
OUR OWN matured, scored observations. Nothing else, ever.

A competitor-seeded prior moves `prior_alpha`/`prior_beta` and therefore
`alpha`/`beta`; it leaves `n_obs` at zero. That is not a bookkeeping nicety --
REQ-005's evidence threshold gates on `n_obs` specifically, so it is the one
counter that decides whether the system is allowed to act. A promotion path
checking `posterior_prob >= 0.8` alone would fire happily on a prior seeded from
other people's audiences the moment that prior implied a confident mean, which
is CLAUDE.md's named worst failure -- an `[M]` laundered into a fact -- reached
through arithmetic rather than through prose.

Widened by 06-03, and what that added
---------------------------------------
Plan 06-01 was a tracer with no pooling and no confidence signal. 06-03 adds
both, HERE rather than in `strategy/`, for the reason the single-ACCESSOR rule
above states: both read `posteriors`' statistical columns, so both belong to the
one module allowed to. What crosses the package boundary to
`strategy.allocator` is a CALLABLE (`make_confidence_bandit`), which is the
narrow thing the seam was designed for -- `strategy/` still imports nothing from
`learning/`.

`shrunk_rate` is REQ-022's mechanism: `w = n/(n+k)` empirical-Bayes shrinkage
toward the nearest populated parent scope. `k` is `pooling_shrinkage_k`, which
is NULL today, so the production path refuses. 06-RESEARCH's A2 recommends
setting `k` equal to REQ-005's own evidence-threshold figure (~20-30) so the two
rules tell one story about the same data -- that is an [ASSUMED] operator
recommendation and it lives in `config/invariants.yaml`'s comment, never as a
number in this file.

06-02 owns sufficiency; 06-04 owns promotion.

Per BRAND since migration 037 (2026-10-25)
-------------------------------------------
Two stored levels: `global` (the portfolio, `asset_id` NULL) and `asset` (one
brand, own evidence only, always on Beta(1,1)). A brand's belief is POOLED at
read time (`read_pooled_posterior`) from its own row plus the OTHER brands'
rows -- leave-one-out, capped at `pooling_shrinkage_k`, other genres discounted
by `pooling_cross_genre_factor`. The pooled prior is never stored: a stored one
would go stale the moment another brand folded, and it would be a second door
for evidence that is not ours (037's `posteriors_asset_rows_uninformative`).
`.planning/PLAN-per-brand-learning.md` section 3 has the arithmetic and its reasons.

Every proof of this module runs against CONSTRUCTED rows. Production holds zero
`posteriors` rows and zero `post_scores` rows (verified 2026-09-06). Nothing
here has ever been exercised against a measured observation.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import math
from collections.abc import Mapping, Sequence
from typing import Any

import psycopg

from config.story_types import NON_LEVELS
from config.settings import (
    get_competitor_prior_weight,
    get_pooling_cross_genre_factor,
    get_pooling_shrinkage_k,
)

__all__ = [
    "BackfillRefused",
    "HierarchyBroken",
    "HierarchyDiscrepancy",
    "PooledPosterior",
    "PosteriorRecord",
    "PoolingUnmeasurable",
    "PriorAlreadySeeded",
    "PriorScopeRefused",
    "PriorTooStrong",
    "ShrunkRate",
    "PRIOR_SOURCES",
    "PRIOR_SOURCE_COMPETITOR",
    "PRIOR_SOURCE_PORTFOLIO",
    "PRIOR_SOURCE_UNINFORMATIVE",
    "POSTERIOR_SCOPES",
    "SCOPE_CHAIN",
    "asset_belief_keys",
    "audit_hierarchy",
    "backfill_asset_level",
    "confidence_signal",
    "credible_interval",
    "make_confidence_bandit",
    "read_pooled_posterior",
    "asset_belief_keys_for",
    "family_member_own_counts",
    "read_posterior",
    "seed_prior",
    "shrinkage_weight",
    "shrunk_rate",
    "update_posterior",
]


#: `posteriors.prior_source`, migration 014's closed vocabulary.
#:
#: Restated nowhere else in production code. A test asserts three-way agreement
#: between these constants, the vocabulary migration 014's file declares, and the
#: CHECK the live database enforces -- because `apply_pending` never re-runs an
#: applied file, so once 014 has run its text could say anything and every
#: database assertion would still pass (the WINDOWS #33 trap, found between the
#: migrations directory and the suite's own database).
PRIOR_SOURCE_UNINFORMATIVE = "uninformative"
PRIOR_SOURCE_COMPETITOR = "competitor"
#: Migration 037. The provenance a POOLED record reports: its prior was built
#: from other brands' own evidence. Never stored -- 037's CHECK keeps every
#: asset row uninformative -- and never accepted by `seed_prior`.
PRIOR_SOURCE_PORTFOLIO = "portfolio"
PRIOR_SOURCES: tuple[str, ...] = (
    PRIOR_SOURCE_UNINFORMATIVE,
    PRIOR_SOURCE_COMPETITOR,
    PRIOR_SOURCE_PORTFOLIO,
)

#: `posteriors.scope`, migration 037's closed vocabulary. 'platform' and
#: 'channel' left with 037: neither ever had a writer, and 'channel' never had
#: a channel key to say WHICH channel (037's header has the full reason).
POSTERIOR_SCOPES: tuple[str, ...] = ("global", "asset")

#: The same scopes as a HIERARCHY, narrowest first.
#:
#: `POSTERIOR_SCOPES` is a vocabulary and says nothing about which contains
#: which; pooling needs the containment order and it is written down once, here,
#: rather than re-derived at each site that walks upward. A test asserts the two
#: hold the same members, so adding a scope to the CHECK without placing it in
#: the hierarchy is a red test rather than a level nothing pools toward.
SCOPE_CHAIN: tuple[str, ...] = ("asset", "global")

#: Where `confidence_signal` looks for a combination's attribute beliefs when
#: no brand is named. The calendar no longer uses it: since the per-brand
#: rollout's last step both strategy call sites build their bandit with
#: `scope='asset'` and the run's brand. This default stays the portfolio level
#: for callers that genuinely ask about the portfolio.
CONFIDENCE_SCOPE = "global"


class PriorAlreadySeeded(Exception):
    """
    A prior was seeded twice for the same (scope, attribute, value).

    A ONE-WAY DOOR, refused rather than blended. Re-seeding would fold the same
    competitor evidence in twice, and the second fold would be invisible: the
    row's `prior_alpha`/`prior_beta` would simply be larger, with nothing on it
    recording that they had been written more than once. 06-RESEARCH's A3 makes
    prior initialization the single point where third-party evidence may enter,
    precisely so the confound is containable; a re-seed re-opens it.
    """


class PriorTooStrong(Exception):
    """
    A seed asks for more pseudo-observations than `competitor_prior_weight` allows.
    """


class PriorScopeRefused(Exception):
    """
    A prior was asked for anywhere but the global level, or from the portfolio.

    One door for third-party evidence (06-RESEARCH A3), and 037 puts it at the
    portfolio: an asset row is that brand's own posts on Beta(1,1) and nothing
    else, and its borrowed prior is computed at read time. A seeded asset row
    would be a second door, and a 'portfolio' seed would be a stored copy of a
    number that goes stale the next time any other brand folds.
    """


class HierarchyBroken(Exception):
    """
    A brand holds a belief the portfolio does not. The fold writes both levels in
    one transaction, so this is a row written some other way -- refused rather
    than pooled against a portfolio level that is not there.
    """


class BackfillRefused(Exception):
    """`backfill_asset_level` was asked to write a level that already exists."""


class PoolingUnmeasurable(Exception):
    """
    There is nothing to shrink toward, so no shrunk rate is computed.

    `strategy/correlation.py`'s `AssociationUnmeasurable` precedent, for the
    same reason it gives: a degenerate input answered with a plausible-looking
    number (`0.5`, or the child's own rate, or the pool's) is indistinguishable
    downstream from a real one. Three cases raise this:

      * the child belief does not exist -- there is no rate to shrink;
      * no parent scope holds a belief -- there is no pool;
      * neither side holds a single OWN observation -- both sides are pure
        prior, so "borrowing strength" would be one invented belief pulled
        toward another, which is CLAUDE.md's named worst failure reached
        through arithmetic instead of through prose.
    """


@dataclasses.dataclass(frozen=True)
class PosteriorRecord:
    """
    One `posteriors` row, with its provenance attached and not detachable.

    Frozen, and carrying `prior_source`/`prior_alpha`/`prior_beta` alongside the
    live `alpha`/`beta`, so "how much of this belief is ours" is answerable from
    the object a caller already holds. The precedent is
    `strategy/correlation.py`'s `PairCorrelation`: a value plus the metadata a
    caller cannot honestly discard.

    No `__bool__` and no `__len__` -- see `learning.playbook.PlaybookEntry`,
    which carries the same prohibition for the reason REQ-006 states outright.
    """

    id: int
    scope: str
    attribute: str
    value: str
    alpha: float
    beta: float
    #: OWN matured observations only. Never incremented by `seed_prior`.
    n_obs: int
    prior_source: str
    prior_alpha: float
    prior_beta: float
    updated_at: dt.datetime | None = None
    #: The brand this belief is about; `None` for the portfolio (`global`).
    asset_id: int | None = None

    @property
    def mean(self) -> float:
        """The Beta mean. A number, never a verdict -- see `n_obs`."""
        return self.alpha / (self.alpha + self.beta)

    @property
    def is_competitor_seeded(self) -> bool:
        return self.prior_source == PRIOR_SOURCE_COMPETITOR


# ---------------------------------------------------------------------------
# The credible interval
# ---------------------------------------------------------------------------
#
# Hand-rolled, because this project has no scipy and 06-RESEARCH's "Don't
# Hand-Roll" table is explicit that the alternative it would accept -- a normal
# approximation -- is "measurably wrong at very small n, which is precisely when
# REQ-006 most needs the interval to be honest". Every belief this system holds
# for the next several months will be at very small n.
#
# So this is the EXACT interval: the regularized incomplete beta function by
# Lentz's continued fraction (the standard Numerical Recipes formulation),
# bisected for the quantile. Deterministic, ~60 lines, and checkable against
# closed forms -- Beta(1,1) is uniform so its q-quantile is q exactly, and
# Beta(2,1) has CDF x^2 so its q-quantile is sqrt(q). The tests assert both
# rather than trusting the implementation to be right because it looks standard.

_BETACF_MAX_ITERATIONS = 300
_BETACF_EPSILON = 3.0e-14
_BETACF_TINY = 1.0e-300
_QUANTILE_TOLERANCE = 1.0e-12
_QUANTILE_MAX_ITERATIONS = 200


def _betacf(a: float, b: float, x: float) -> float:
    """Continued fraction for the incomplete beta function (Lentz's method)."""
    qab = a + b
    qap = a + 1.0
    qam = a - 1.0
    c = 1.0
    d = 1.0 - qab * x / qap
    if abs(d) < _BETACF_TINY:
        d = _BETACF_TINY
    d = 1.0 / d
    h = d
    for m in range(1, _BETACF_MAX_ITERATIONS + 1):
        m2 = 2 * m
        aa = m * (b - m) * x / ((qam + m2) * (a + m2))
        d = 1.0 + aa * d
        if abs(d) < _BETACF_TINY:
            d = _BETACF_TINY
        c = 1.0 + aa / c
        if abs(c) < _BETACF_TINY:
            c = _BETACF_TINY
        d = 1.0 / d
        h *= d * c
        aa = -(a + m) * (qab + m) * x / ((a + m2) * (qap + m2))
        d = 1.0 + aa * d
        if abs(d) < _BETACF_TINY:
            d = _BETACF_TINY
        c = 1.0 + aa / c
        if abs(c) < _BETACF_TINY:
            c = _BETACF_TINY
        d = 1.0 / d
        delta = d * c
        h *= delta
        if abs(delta - 1.0) < _BETACF_EPSILON:
            break
    return h


def _regularized_incomplete_beta(a: float, b: float, x: float) -> float:
    """`I_x(a, b)` -- the Beta(a, b) CDF evaluated at x."""
    if x <= 0.0:
        return 0.0
    if x >= 1.0:
        return 1.0
    front = math.exp(
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + a * math.log(x)
        + b * math.log1p(-x)
    )
    if x < (a + 1.0) / (a + b + 2.0):
        return front * _betacf(a, b, x) / a
    return 1.0 - math.exp(
        math.lgamma(a + b)
        - math.lgamma(a)
        - math.lgamma(b)
        + b * math.log1p(-x)
        + a * math.log(x)
    ) * _betacf(b, a, 1.0 - x) / b


def _beta_quantile(a: float, b: float, q: float) -> float:
    """The q-quantile of Beta(a, b), by bisection on the CDF."""
    lo, hi = 0.0, 1.0
    for _ in range(_QUANTILE_MAX_ITERATIONS):
        mid = 0.5 * (lo + hi)
        if _regularized_incomplete_beta(a, b, mid) < q:
            lo = mid
        else:
            hi = mid
        if hi - lo < _QUANTILE_TOLERANCE:
            break
    return 0.5 * (lo + hi)


def credible_interval(
    alpha: float, beta: float, *, level: float
) -> tuple[float, float]:
    """
    The equal-tailed `level` credible interval of Beta(alpha, beta).

    `level` is supplied by the caller and is never defaulted here. It is a
    governance number -- `evidence_thresholds.<kpi>.credible_level` in
    config/invariants.yaml, read through `settings.get_evidence_precision` --
    and a default in this function would be that number with nobody's name on
    it.

    Equal-tailed rather than highest-density: for a skewed Beta at small n the
    two differ, and the equal-tailed interval is the one whose definition a
    reader can check by hand against the CDF. An interval nobody can verify is
    the wrong instrument for a requirement about honesty.
    """
    if not math.isfinite(alpha) or not math.isfinite(beta) or alpha <= 0 or beta <= 0:
        raise ValueError(
            f"Beta parameters must be positive and finite; got "
            f"alpha={alpha!r}, beta={beta!r}"
        )
    if not math.isfinite(level) or not (0.0 < level < 1.0):
        raise ValueError(
            f"credible level must be strictly inside (0, 1); got {level!r}. A "
            f"level of 1 is an interval covering everything, which no evidence "
            f"can narrow."
        )
    tail = (1.0 - level) / 2.0
    return (
        _beta_quantile(alpha, beta, tail),
        _beta_quantile(alpha, beta, 1.0 - tail),
    )


# ---------------------------------------------------------------------------
# The row accessors
# ---------------------------------------------------------------------------


def _row_to_record(row: Any) -> PosteriorRecord:
    return PosteriorRecord(
        id=int(row[0]),
        scope=str(row[1]),
        attribute=str(row[2]),
        value=str(row[3]),
        alpha=float(row[4]),
        beta=float(row[5]),
        n_obs=int(row[6]),
        prior_source=str(row[7]),
        prior_alpha=float(row[8]),
        prior_beta=float(row[9]),
        updated_at=row[10],
        asset_id=None if row[11] is None else int(row[11]),
    )


def read_posterior(
    conn: psycopg.Connection,
    *,
    scope: str,
    attribute: str,
    value: str,
    asset_id: int | None = None,
) -> PosteriorRecord | None:
    """
    The typed read. Returns `None` when no belief exists -- never a zeroed row.

    A fabricated `Beta(1, 1)` for a missing key would be indistinguishable from
    a real uninformative prior somebody deliberately seeded, and the caller
    would have no way to tell "we have never looked at this" from "we looked and
    learned nothing". `strategy/correlation.py` refuses the same collapse for
    the same reason.

    `ORDER BY id LIMIT 1` even though migration 015's unique index now makes a
    second row impossible. 06-REVIEW CR-05: this query used to have neither and
    called `.fetchone()`, so if two rows ever existed the answer depended on
    physical row order -- a query about BELIEFS whose result changes with a
    vacuum. The index is the fix; this is the belt, kept because it costs
    nothing and because a query that is deterministic on its own terms does not
    silently become order-dependent again if somebody drops the index.

    `asset_id` names the brand for `scope='asset'` and must be `None` for
    `global` -- `_require_key` refuses the mismatch, so a brand's question can
    never be answered from the portfolio row or the other way round.
    """
    _require_key(scope, asset_id)
    row = conn.execute(
        "SELECT id, scope, attribute, value, alpha, beta, n_obs, "
        "prior_source, prior_alpha, prior_beta, updated_at, asset_id "
        "FROM posteriors "
        "WHERE scope = %s AND asset_id IS NOT DISTINCT FROM %s::bigint "
        "AND attribute = %s AND value = %s "
        "ORDER BY id LIMIT 1",
        (scope, asset_id, attribute, value),
    ).fetchone()
    return None if row is None else _row_to_record(row)


def _require_scope(scope: str) -> str:
    if scope not in POSTERIOR_SCOPES:
        raise ValueError(
            f"scope {scope!r} is not one of {list(POSTERIOR_SCOPES)} "
            f"(migration 037's CHECK). A free-string scope is a belief filed "
            f"under a level nothing will ever reconcile against."
        )
    return scope


def _require_key(scope: str, asset_id: int | None) -> None:
    """
    The Python half of 037's `posteriors_scope_key_shape`: `global` has no
    brand, `asset` has exactly one. Refused here, by name, before a query can
    silently match nothing.
    """
    _require_scope(scope)
    if (scope == "global") != (asset_id is None):
        raise ValueError(
            f"scope {scope!r} with asset_id={asset_id!r}: a global belief "
            f"belongs to no brand and an asset belief to exactly one. Reading "
            f"or writing across that line would file one brand's evidence "
            f"under the portfolio, or the portfolio's under one brand."
        )


def update_posterior(
    conn: psycopg.Connection,
    *,
    scope: str,
    attribute: str,
    value: str,
    successes: int,
    failures: int,
    asset_id: int | None = None,
) -> PosteriorRecord:
    """
    Beta-Binomial conjugate update from OWN observations. Returns the new record.

    `alpha += successes`, `beta += failures`, `n_obs += successes + failures`.
    That last term is the whole reason this function exists rather than a raw
    UPDATE: `n_obs` and the Beta parameters must move together for own evidence
    and must NOT move together for a seeded prior, and a rule that lives in two
    call sites is a rule that holds in one of them.

    Creates the row if it does not exist, with the uninformative Beta(1,1) prior
    migration 002 defaults to, `prior_source='uninformative'`.

    THE INSERT IS `ON CONFLICT ... DO UPDATE`, AND THE PREVIOUS VERSION'S
    REASONING FOR NOT HAVING ONE WAS THE DEFECT (06-REVIEW CR-05). It said:
    "there is no `ON CONFLICT` clause because `posteriors` has no unique
    constraint on (scope, attribute, value) -- only a lookup index -- so the
    read-then-write runs inside one transaction rather than pretending a
    constraint exists." The hazard is named correctly and a transaction does not
    close it: `SELECT ... FOR UPDATE` takes ROW locks, and there is no row to
    lock on the insert path, so at READ COMMITTED two concurrent callers both
    see `existing is None` and both INSERT. Two rows for one belief, after which
    every read picks one of them and half the evidence about that attribute
    disappears -- silently, because `own_evidence`'s audit passes on whichever
    row is read.

    Migration 015 adds the unique index, so the conflict target now exists and
    the second writer folds into the first instead of duplicating it. The
    `SELECT ... FOR UPDATE` is KEPT: it still serialises two updates of an
    EXISTING row, which is the case row locks were always right for, and it is
    what lets the returned record carry the pre-update state for the caller.

    `asset_id` (037): the brand's own row for `scope='asset'`, `None` for the
    portfolio. The two levels have separate partial unique indexes, so the
    insert is TWO literal statements, each naming its own conflict target by
    its own predicate -- one statement with a computed target would be SQL the
    Rule D scan cannot read, and a global write must never be inferable onto an
    asset row's index.
    """
    _require_key(scope, asset_id)
    if successes < 0 or failures < 0:
        raise ValueError(
            f"successes and failures are counts of observations; got "
            f"successes={successes!r}, failures={failures!r}. A negative count "
            f"would un-observe something that happened."
        )

    with conn.transaction():
        existing = conn.execute(
            "SELECT id, scope, attribute, value, alpha, beta, n_obs, "
            "prior_source, prior_alpha, prior_beta, updated_at, asset_id "
            "FROM posteriors "
            "WHERE scope = %s AND asset_id IS NOT DISTINCT FROM %s::bigint "
            "AND attribute = %s AND value = %s FOR UPDATE",
            (scope, asset_id, attribute, value),
        ).fetchone()

        if existing is None and asset_id is not None:
            # The asset twin of the global statement below; the same reasoning
            # applies line for line. Its conflict target is 037's
            # `uq_posteriors_asset_key`.
            row = conn.execute(
                "INSERT INTO posteriors "
                "(scope, asset_id, attribute, value, alpha, beta, n_obs, "
                "prior_source, prior_alpha, prior_beta) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (scope, asset_id, attribute, value) "
                "WHERE asset_id IS NOT NULL DO UPDATE SET "
                "alpha = posteriors.alpha + %s, "
                "beta = posteriors.beta + %s, "
                "n_obs = posteriors.n_obs + %s, "
                "updated_at = now() "
                "RETURNING id, scope, attribute, value, alpha, beta, n_obs, "
                "prior_source, prior_alpha, prior_beta, updated_at, asset_id",
                (
                    scope,
                    asset_id,
                    attribute,
                    value,
                    1.0 + successes,
                    1.0 + failures,
                    successes + failures,
                    PRIOR_SOURCE_UNINFORMATIVE,
                    1.0,
                    1.0,
                    successes,
                    failures,
                    successes + failures,
                ),
            ).fetchone()
            return _row_to_record(row)

        if existing is None:
            # ON CONFLICT DO UPDATE, not DO NOTHING and not a bare INSERT. A
            # concurrent caller that created this key between our SELECT and our
            # INSERT has already committed its own observations, so the honest
            # resolution is to ADD ours to theirs -- which is what a conjugate
            # update means. DO NOTHING would silently drop this run's evidence,
            # and a bare INSERT would raise a raw integrity error from inside a
            # stage transaction with nothing naming the belief it was about.
            #
            # `posteriors.alpha + %s` reads the CURRENT row rather than
            # `excluded.alpha`: `excluded` holds what we tried to insert
            # (1 + successes), which would overwrite the other writer's mass
            # with our own and discard the seeded prior if one existed.
            row = conn.execute(
                "INSERT INTO posteriors "
                "(scope, attribute, value, alpha, beta, n_obs, prior_source, "
                "prior_alpha, prior_beta) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
                "ON CONFLICT (scope, attribute, value) "
                "WHERE asset_id IS NULL DO UPDATE SET "
                "alpha = posteriors.alpha + %s, "
                "beta = posteriors.beta + %s, "
                "n_obs = posteriors.n_obs + %s, "
                "updated_at = now() "
                "RETURNING id, scope, attribute, value, alpha, beta, n_obs, "
                "prior_source, prior_alpha, prior_beta, updated_at, asset_id",
                (
                    scope,
                    attribute,
                    value,
                    1.0 + successes,
                    1.0 + failures,
                    successes + failures,
                    PRIOR_SOURCE_UNINFORMATIVE,
                    1.0,
                    1.0,
                    successes,
                    failures,
                    successes + failures,
                ),
            ).fetchone()
            return _row_to_record(row)

        record = _row_to_record(existing)
        row = conn.execute(
            "UPDATE posteriors SET alpha = %s, beta = %s, n_obs = %s, "
            "updated_at = now() WHERE id = %s "
            "RETURNING id, scope, attribute, value, alpha, beta, n_obs, "
            "prior_source, prior_alpha, prior_beta, updated_at, asset_id",
            (
                record.alpha + successes,
                record.beta + failures,
                record.n_obs + successes + failures,
                record.id,
            ),
        ).fetchone()
        return _row_to_record(row)


def seed_prior(
    conn: psycopg.Connection,
    *,
    scope: str,
    attribute: str,
    value: str,
    alpha0: float,
    beta0: float,
    source: str = PRIOR_SOURCE_COMPETITOR,
) -> PosteriorRecord:
    """
    Initialize a belief's prior ONCE, recording where the prior came from.

    `n_obs` stays at ZERO. This is the function that makes 06-RESEARCH's A3 rule
    mechanical rather than aspirational: however much competitor evidence shaped
    `alpha0`/`beta0`, this row has still seen none of our own posts, and
    REQ-005's threshold reads `n_obs`.

    A competitor seed additionally consults `competitor_prior_weight`, which is
    NULL today -- so no competitor-seeded prior can be written at all until an
    operator decides how much somebody else's audience may say about ours. The
    weight is a CEILING on the pseudo-observations the seed may add
    (`alpha0 + beta0 - 2`, the excess over the uninformative Beta(1,1)), not a
    scaling factor: a ceiling is checkable against a single row afterwards,
    where a scaling factor would leave the caller's intent unrecoverable.

    Refuses a second seed (`PriorAlreadySeeded`). One-way door, by design.

    GLOBAL ONLY since 037 (`PriorScopeRefused`): third-party evidence enters at
    the portfolio and reaches a brand only through `read_pooled_posterior`.
    """
    _require_scope(scope)
    if scope != "global":
        raise PriorScopeRefused(
            f"a prior may only be seeded at scope 'global', not {scope!r}. An "
            f"asset row holds that brand's own posts and nothing else; what it "
            f"borrows is computed at read time, so seeding it would be a second "
            f"door for evidence that is not ours (037)."
        )
    if source == PRIOR_SOURCE_PORTFOLIO:
        raise PriorScopeRefused(
            "'portfolio' is what a POOLED read reports, never a stored seed: a "
            "stored copy of the other brands' evidence goes stale the next time "
            "any of them folds."
        )
    if source not in PRIOR_SOURCES:
        raise ValueError(
            f"prior source {source!r} is not one of {list(PRIOR_SOURCES)} "
            f"(migration 037's CHECK)."
        )
    if (
        not math.isfinite(alpha0)
        or not math.isfinite(beta0)
        or alpha0 <= 0
        or beta0 <= 0
    ):
        raise ValueError(
            f"Beta seed parameters must be positive and finite; got "
            f"alpha0={alpha0!r}, beta0={beta0!r}"
        )

    if source == PRIOR_SOURCE_COMPETITOR:
        ceiling = get_competitor_prior_weight()
        pseudo_observations = (alpha0 - 1.0) + (beta0 - 1.0)
        if pseudo_observations > ceiling:
            raise PriorTooStrong(
                f"seeding {attribute}={value!r} would add "
                f"{pseudo_observations:.3f} pseudo-observations from competitor "
                f"evidence, above the configured competitor_prior_weight of "
                f"{ceiling}. The ceiling is how much somebody else's audience "
                f"is allowed to say about ours before we have posted anything."
            )

    with conn.transaction():
        # THE DOOR IS SHUT BY THE DATABASE, NOT BY THE READ ABOVE IT
        # (06-REVIEW CR-05). This used to be a `SELECT ... FOR UPDATE` followed
        # by a Python `if existing is not None: raise`. `FOR UPDATE` locks ROWS,
        # and on the seed path there is no row to lock -- so two concurrent
        # seeders both saw `None`, both inserted, and the same third-party
        # evidence went in twice with nothing on either row recording it. That
        # is CLAUDE.md's named worst failure, `[M]`-into-fact, arriving through
        # the one mechanism built to contain it.
        #
        # `ON CONFLICT DO NOTHING` + a rowcount check makes the refusal the
        # DATABASE's answer. The loser of the race inserts zero rows and raises,
        # whichever order they arrive in.
        cursor = conn.execute(
            "INSERT INTO posteriors "
            "(scope, attribute, value, alpha, beta, n_obs, prior_source, "
            "prior_alpha, prior_beta) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
            "ON CONFLICT (scope, attribute, value) WHERE asset_id IS NULL "
            "DO NOTHING "
            "RETURNING id, scope, attribute, value, alpha, beta, n_obs, "
            "prior_source, prior_alpha, prior_beta, updated_at, asset_id",
            (
                scope,
                attribute,
                value,
                alpha0,
                beta0,
                # ZERO. Not a placeholder, not a TODO: see the module docstring.
                0,
                source,
                alpha0,
                beta0,
            ),
        )
        row = cursor.fetchone()
        if row is not None:
            return _row_to_record(row)

        # We lost. Re-read the winner so the refusal names what is actually on
        # the row rather than what we were about to write -- an operator reading
        # this needs to know whose prior is in force, not whose was refused.
        existing = conn.execute(
            "SELECT id, prior_source, prior_alpha, prior_beta FROM posteriors "
            "WHERE scope = %s AND asset_id IS NULL "
            "AND attribute = %s AND value = %s "
            "ORDER BY id LIMIT 1",
            (scope, attribute, value),
        ).fetchone()
        raise PriorAlreadySeeded(
            f"a posterior already exists for ({scope}, {attribute}, "
            f"{value!r}) with prior_source={existing[1]!r} and seed "
            f"({existing[2]}, {existing[3]}). A prior is initialized once "
            f"and never re-blended: a second seed folds the same "
            f"third-party evidence in twice and leaves nothing on the row "
            f"recording that it happened."
        )


# ---------------------------------------------------------------------------
# REQ-022: hierarchical shrinkage
# ---------------------------------------------------------------------------
#
# The model, written out so it is checkable by hand rather than trusted because
# it looks standard:
#
#     shrunk = w * raw_rate(child) + (1 - w) * pooled_rate(parent)
#     w      = n / (n + k)
#
# `n` is the CHILD's own observation count and nothing else. Not `alpha + beta`
# -- that carries any seeded prior's pseudo-observations, and a competitor seed
# would then buy a channel confidence in itself for posts somebody else made.
# This is the single arithmetic expression where threat T-06-11 either holds or
# does not, and it is one line for exactly that reason.
#
# `raw_rate` is the child's Beta MEAN, which at `n = 0` is precisely its prior
# and at any `n` is the Laplace-smoothed rate. That is the quantity this module
# has; an unsmoothed `successes/n` is not recoverable from a row that also holds
# a prior. It does not matter at `n = 0` because `w = 0` discards it there.
#
# This is [ASSUMED] standard empirical-Bayes shrinkage. Neither REQUIREMENTS.md
# nor the brief specifies a formula -- both state the PROPERTY -- and no source
# in this project is being cited for `n/(n+k)`. It is not a measured fact and
# must never be written up as one.


@dataclasses.dataclass(frozen=True)
class ShrunkRate:
    """
    One pooled rate with every input that produced it still attached.

    `PairCorrelation`'s and `PosteriorRecord`'s pattern: a number a caller
    cannot honestly separate from what it was computed from. `weight` and
    `raw_n_obs` ride along so "how much of this is the channel's own view" is
    answerable without recomputing anything, which is what makes REQ-022's
    second clause auditable after the fact rather than only at the call site.

    No `__bool__` and no `__len__`, for `PlaybookEntry`'s reason: a shrunk rate
    of `0.0` is a strongly held belief that something does NOT work, and it must
    never collapse to "no belief".
    """

    scope: str
    parent_scope: str
    attribute: str
    value: str
    raw_rate: float
    raw_n_obs: int
    pooled_rate: float
    pooled_n_obs: int
    weight: float
    shrunk: float
    k: float
    parent_prior_source: str

    @property
    def parent_is_competitor_seeded(self) -> bool:
        """
        Did the pool this belief borrowed from START from somebody else's data?

        A fact carried forward deliberately. The seed moves WHERE the pool
        starts (06-RESEARCH A3) and never how much a thin channel trusts
        itself -- but a reader of the shrunk number is entitled to know that the
        thing it was pulled toward was initialized from third-party evidence.
        """
        return self.parent_prior_source == PRIOR_SOURCE_COMPETITOR


def shrinkage_weight(n_obs: float, k: float) -> float:
    """
    `w = n / (n + k)`. How much a belief is allowed to trust its own evidence.

    Pure arithmetic and public on purpose: this is the citable formula, and a
    formula nobody can evaluate without a database is a formula nobody checks.

    `k` is validated to the same rule `get_pooling_shrinkage_k` enforces, so an
    explicitly-passed `k` cannot be laxer than the governed one. Below 1 the
    parent would carry less weight than a single observation of our own, which
    is shrinkage that does not shrink.
    """
    if not math.isfinite(k) or k < 1.0:
        raise ValueError(
            f"pooling_shrinkage_k must be finite and at least 1; got {k!r}. "
            f"Below 1 the parent carries less weight than one observation of "
            f"our own."
        )
    n = float(n_obs)
    if not math.isfinite(n) or n < 0.0:
        raise ValueError(
            f"n_obs is a count of observations and must be non-negative and "
            f"finite; got {n_obs!r}."
        )
    return n / (n + k)


def _resolve_k(k: float | None) -> float:
    """
    ONE resolution point, mirroring how the allocator resolves the exploration
    floor: an explicit value or the fail-closed getter, never a literal.
    """
    if k is None:
        return get_pooling_shrinkage_k()
    return float(k)


def _parent_candidates(scope: str, parent_scope: str | None) -> tuple[str, ...]:
    position = SCOPE_CHAIN.index(scope)
    above = SCOPE_CHAIN[position + 1 :]
    if parent_scope is None:
        return above
    _require_scope(parent_scope)
    if parent_scope not in above:
        raise ValueError(
            f"parent_scope {parent_scope!r} is not above {scope!r} in the "
            f"hierarchy {list(SCOPE_CHAIN)}. Pooling borrows strength from a "
            f"level that CONTAINS this one; pooling downward, or sideways, "
            f"would let a narrower belief masquerade as a wider one."
        )
    return (parent_scope,)


def shrunk_rate(
    conn: psycopg.Connection,
    *,
    attribute: str,
    value: str,
    asset_id: int | None = None,
    scope: str = "asset",
    parent_scope: str | None = None,
    k: float | None = None,
) -> ShrunkRate:
    """
    REQ-022's partial pooling: a thin belief borrows strength from its parent.

    Walks `SCOPE_CHAIN` upward from `scope` to the first level that actually
    holds a belief, unless `parent_scope` names one. Since 037 the chain is
    brand -> portfolio, and the parent level carries no brand key.

    This is REQ-022's mechanism in its original form -- the parent INCLUDES the
    child's own posts. The production read for a brand is
    `read_pooled_posterior`, which is leave-one-out and genre-discounted; the
    two agree on the weight formula `w = n/(n+m)`, not on the pool.

    Refuses (`PoolingUnmeasurable`) rather than returning a plausible number --
    see that exception for the three cases and the precedent.
    """
    _require_key(scope, asset_id)
    candidates = _parent_candidates(scope, parent_scope)
    resolved_k = _resolve_k(k)

    child = read_posterior(
        conn, scope=scope, attribute=attribute, value=value, asset_id=asset_id
    )
    if child is None:
        raise PoolingUnmeasurable(
            f"no belief exists at scope {scope!r} for {attribute}={value!r}, "
            f"so there is no rate to shrink. A missing row is not a rate of "
            f"zero and not the pool: it is the absence of a belief."
        )

    parent: PosteriorRecord | None = None
    for candidate in candidates:
        parent = read_posterior(
            conn,
            scope=candidate,
            attribute=attribute,
            value=value,
            asset_id=None if candidate == "global" else asset_id,
        )
        if parent is not None:
            break
    if parent is None:
        raise PoolingUnmeasurable(
            f"{attribute}={value!r} has a belief at scope {scope!r} but none at "
            f"any parent scope (looked at {list(candidates)} of "
            f"{list(SCOPE_CHAIN)}), so there is nothing to shrink toward. "
            f"Returning the child's own rate would silently turn partial "
            f"pooling off; returning a midpoint would invent a pool."
        )

    if child.n_obs == 0 and parent.n_obs == 0:
        raise PoolingUnmeasurable(
            f"{attribute}={value!r} has n_obs = 0 at scope {scope!r} AND n_obs "
            f"= 0 at scope {parent.scope!r}. Neither side holds one of OUR OWN "
            f"matured observations, so a pooled rate here would be one invented "
            f"belief pulled toward another and would be indistinguishable "
            f"afterwards from a measured one."
        )

    weight = shrinkage_weight(child.n_obs, resolved_k)
    return ShrunkRate(
        scope=child.scope,
        parent_scope=parent.scope,
        attribute=attribute,
        value=value,
        raw_rate=child.mean,
        raw_n_obs=child.n_obs,
        pooled_rate=parent.mean,
        pooled_n_obs=parent.n_obs,
        weight=weight,
        shrunk=weight * child.mean + (1.0 - weight) * parent.mean,
        k=resolved_k,
        parent_prior_source=parent.prior_source,
    )


# ---------------------------------------------------------------------------
# Per-brand pooling (037; PLAN-per-brand-learning.md section 3)
# ---------------------------------------------------------------------------
#
# For brand a and belief attribute=value, with s/f the OWN successes/failures:
#
#   within  = the other brands of a's genre      S_w, F_w, N_w = sum of their s, f, n
#   cross   = every other brand                  S_c, F_c, N_c
#   p_w     = (pa + S_w) / (pa + pb + N_w)        pa/pb = the global row's prior
#   p_c     = (pa + S_c) / (pa + pb + N_c)        (Beta(1,1) unless competitor-seeded)
#   m_w     = min(k, N_w)
#   m_c     = rho * min(k - m_w, N_c)             rho = pooling_cross_genre_factor
#   m       = m_w + m_c,  p = (m_w p_w + m_c p_c) / m
#   prior   = Beta(1 + m p, 1 + m (1 - p))
#   pooled  = Beta(prior_alpha + s_a, prior_beta + f_a),  n_obs = n_a
#
# Why each piece, briefly (the plan has the long form):
#   * LEAVE-ONE-OUT -- the brand's own posts are the likelihood; counting them
#     in the prior too is pooling a brand toward itself.
#   * CAPPED AT k -- uncapped, ~150 gin-rummy observations would outvote a chess
#     app until it had posted ~150 times. Capped, after k posts of its own a
#     brand weighs itself equally with the whole portfolio.
#   * m <= N -- a prior never claims more evidence than exists; N = 0 -> m = 0.
#   * GENRE (operator decision 3) -- the brand's own genre fills the cap first;
#     another genre only tops up what is missing, at rho. [ASSUMED] like k.
#
# REQ-006 is untouched: `learning.evidence.own_evidence` subtracts
# `prior_alpha`/`prior_beta`, so the borrowed mass never counts toward
# sufficiency and `n_obs` stays the brand's own posts. It stays the ONE
# subtraction site.


@dataclasses.dataclass(frozen=True)
class PooledPosterior:
    """
    A brand's belief with its borrowed prior, and every input that built it.

    `record` is an ordinary `PosteriorRecord` (scope 'asset', the brand's own
    row id and `n_obs`), so it goes through `own_evidence` and
    `credible_interval` exactly as a stored row does. The rest rides along so
    "how much of this is other brands' data" is answerable from the object --
    `prior_pseudo_obs` is what the playbook stores beside the number.

    No `__bool__`, no `__len__` -- `PosteriorRecord`'s reason.
    """

    record: PosteriorRecord
    #: Total borrowed pseudo-observations, `m_within + m_cross`.
    prior_pseudo_obs: float
    m_within: float
    m_cross: float
    #: Other brands' own observations behind each half, before the cap.
    n_within: int
    n_cross: int
    #: The pooled-toward rate of each half (meaningful only where its m > 0).
    p_within: float
    p_cross: float
    k: float
    cross_genre_factor: float
    genre: str | None
    #: FAMILY borrowing (operator 2026-11-25, `learning/families.py`). Zero /
    #: None when the label has no family, the factor is 0, or the attribute has
    #: no families. Included in `prior_pseudo_obs`; never in `n_obs`.
    family: str | None = None
    m_family_within: float = 0.0
    m_family_cross: float = 0.0
    #: Sibling labels' own observations behind each half, before the cap.
    n_family_within: int = 0
    n_family_cross: int = 0
    family_factor: float = 0.0

    @property
    def m_family(self) -> float:
        return self.m_family_within + self.m_family_cross

    @property
    def own_n(self) -> int:
        return self.record.n_obs

    @property
    def own_mean(self) -> float:
        """The brand's own-only Beta(1 + s, 1 + f) mean -- decision 1's second bar."""
        own_alpha = 1.0 + (self.record.alpha - self.record.prior_alpha)
        own_beta = 1.0 + (self.record.beta - self.record.prior_beta)
        return own_alpha / (own_alpha + own_beta)


def read_pooled_posterior(
    conn: psycopg.Connection,
    *,
    asset_id: int,
    attribute: str,
    value: str,
    genres: Mapping[int, str | None],
    k: float | None = None,
    cross_genre_factor: float | None = None,
    families: Mapping[tuple[int, str, str], str | None] | None = None,
    family_factor: float | None = None,
) -> PooledPosterior | None:
    """
    The brand's belief, pooled with the other brands'. See the block above.

    FAMILIES (operator 2026-11-25, `learning/families.py`). For `hook_type` and
    `topic_cluster`, the label also borrows from its family SIBLINGS -- other
    labels in the same family, on other brands AND on this brand -- at
    `pooling_family_factor` (x the genre factor across genres), and only into
    the part of the `k` cap the exact-label borrowing left unfilled. Counted
    in cap SLOTS, so exact + family slots <= k and borrowed mass <= k. This
    brand's own siblings count as within-genre (same audience). Sibling
    evidence is prior only: `n_obs` stays this label's own count, so
    `own_evidence` -- REQ-005 eligibility, REQ-006 validation -- sees none of
    it. `families` is `learning.families.family_map(conn)`; pass it in a loop
    (read once). Omitted, it is read here. A factor of 0, an unmapped label or
    a NULL family reproduces the exact-label reader byte for byte.

    `None` when the brand holds no row for this belief: missing is not zero,
    and a pooled record with nothing of the brand's own in it is the portfolio
    wearing the brand's name. (Operator decision 2 -- what a zero-post brand is
    SHOWN -- is a reader's job, not this function's.)

    `genres` maps asset id -> genre word and is REQUIRED: a default would decide
    silently that every brand is alike. An asset missing from it, or mapped to
    `None`, has no genre -- everything it borrows is discounted as cross-genre,
    the direction that borrows less.

    Raises `HierarchyBroken` when the brand has a row and the portfolio does not.
    """
    resolved_k = _resolve_k(k)
    rho = (
        get_pooling_cross_genre_factor()
        if cross_genre_factor is None
        else float(cross_genre_factor)
    )
    if not math.isfinite(rho) or not (0.0 <= rho <= 1.0):
        raise ValueError(f"cross_genre_factor must be in [0, 1]; got {rho!r}.")

    own = read_posterior(
        conn, scope="asset", asset_id=asset_id, attribute=attribute, value=value
    )
    if own is None:
        return None
    portfolio = read_posterior(
        conn, scope="global", attribute=attribute, value=value
    )
    if portfolio is None:
        raise HierarchyBroken(
            f"asset {asset_id} holds a belief about {attribute}={value!r} and "
            f"the portfolio holds none. The fold writes both levels in one "
            f"transaction, so this row came from somewhere else."
        )

    genre = genres.get(asset_id)
    others = conn.execute(
        "SELECT asset_id, alpha - prior_alpha, beta - prior_beta, n_obs "
        "FROM posteriors "
        "WHERE scope = 'asset' AND attribute = %s AND value = %s "
        "AND asset_id <> %s",
        (attribute, value, asset_id),
    ).fetchall()

    s_w = f_w = s_c = f_c = 0.0
    n_w = n_c = 0
    for other_id, s, f, n in others:
        if genre is not None and genres.get(int(other_id)) == genre:
            s_w, f_w, n_w = s_w + float(s), f_w + float(f), n_w + int(n)
        else:
            s_c, f_c, n_c = s_c + float(s), f_c + float(f), n_c + int(n)

    pa, pb = portfolio.prior_alpha, portfolio.prior_beta
    p_within = (pa + s_w) / (pa + pb + n_w)
    p_cross = (pa + s_c) / (pa + pb + n_c)
    m_within = min(resolved_k, float(n_w))
    cross_slots = min(resolved_k - m_within, float(n_c))
    m_cross = rho * cross_slots
    m = m_within + m_cross
    weighted = m_within * p_within + m_cross * p_cross

    fam = _family_borrowing(
        conn, asset_id=asset_id, attribute=attribute, value=value,
        genre=genre, genres=genres, families=families,
        family_factor=family_factor, rho=rho,
        budget=resolved_k - m_within - cross_slots, pa=pa, pb=pb,
    )
    if fam is not None:
        m = m + fam["m_w"] + fam["m_c"]
        weighted = weighted + fam["m_w"] * fam["p_w"] + fam["m_c"] * fam["p_c"]
    p = weighted / m if m > 0 else 0.0

    prior_alpha = 1.0 + m * p
    prior_beta = 1.0 + m * (1.0 - p)
    own_s = own.alpha - own.prior_alpha
    own_f = own.beta - own.prior_beta
    record = dataclasses.replace(
        own,
        alpha=prior_alpha + own_s,
        beta=prior_beta + own_f,
        prior_alpha=prior_alpha,
        prior_beta=prior_beta,
        prior_source=PRIOR_SOURCE_PORTFOLIO if m > 0 else PRIOR_SOURCE_UNINFORMATIVE,
    )
    return PooledPosterior(
        record=record,
        prior_pseudo_obs=m,
        m_within=m_within,
        m_cross=m_cross,
        n_within=n_w,
        n_cross=n_c,
        p_within=p_within,
        p_cross=p_cross,
        k=resolved_k,
        cross_genre_factor=rho,
        genre=genre,
        **({} if fam is None else {
            "family": fam["family"],
            "m_family_within": fam["m_w"],
            "m_family_cross": fam["m_c"],
            "n_family_within": fam["n_w"],
            "n_family_cross": fam["n_c"],
            "family_factor": fam["factor"],
        }),
    )


def _family_borrowing(
    conn: psycopg.Connection,
    *,
    asset_id: int,
    attribute: str,
    value: str,
    genre: str | None,
    genres: Mapping[int, str | None],
    families: Mapping[tuple[int, str, str], str | None] | None,
    family_factor: float | None,
    rho: float,
    budget: float,
    pa: float,
    pb: float,
) -> dict[str, Any] | None:
    """
    The family half of a pooled prior, or None when there is none to add.

    None (not zeros) whenever the label has no family, the factor is 0 or the
    cap is already full, so the caller's arithmetic is untouched -- that is
    what makes "factor 0 == the exact-label reader" byte-identical.
    """
    from learning.families import FAMILY_ATTRIBUTES, family_map

    if attribute not in FAMILY_ATTRIBUTES or budget <= 0:
        return None
    if family_factor is None:
        from config.settings import get_pooling_family_factor

        family_factor = get_pooling_family_factor()
    phi = float(family_factor)
    if not math.isfinite(phi) or not (0.0 <= phi <= 1.0):
        raise ValueError(f"family_factor must be in [0, 1]; got {phi!r}.")
    if phi == 0.0:
        return None
    if families is None:
        families = family_map(conn)
    family = families.get((int(asset_id), attribute, value))
    if family is None:
        return None
    # Siblings: same attribute and family, a DIFFERENT label (the same label on
    # another brand is exact-label evidence, already counted above).
    siblings = {
        (a, v) for (a, attr, v), f in families.items()
        if attr == attribute and f == family and v != value
    }
    if not siblings:
        return None
    rows = conn.execute(
        "SELECT asset_id, value, alpha - prior_alpha, beta - prior_beta, n_obs "
        "FROM posteriors WHERE scope = 'asset' AND attribute = %s "
        "AND value = ANY(%s)",
        (attribute, sorted({v for _, v in siblings})),
    ).fetchall()
    s_w = f_w = s_c = f_c = 0.0
    n_w = n_c = 0
    for other_id, label, s, f, n in rows:
        if (int(other_id), str(label)) not in siblings:
            continue
        same_audience = int(other_id) == int(asset_id) or (
            genre is not None and genres.get(int(other_id)) == genre
        )
        if same_audience:
            s_w, f_w, n_w = s_w + float(s), f_w + float(f), n_w + int(n)
        else:
            s_c, f_c, n_c = s_c + float(s), f_c + float(f), n_c + int(n)
    slots_w = min(budget, float(n_w))
    slots_c = min(budget - slots_w, float(n_c))
    m_w = phi * slots_w
    m_c = phi * rho * slots_c
    if m_w + m_c <= 0:
        return None
    return {
        "family": family,
        "factor": phi,
        "m_w": m_w,
        "m_c": m_c,
        "n_w": n_w,
        "n_c": n_c,
        "p_w": (pa + s_w) / (pa + pb + n_w),
        "p_c": (pa + s_c) / (pa + pb + n_c),
    }


@dataclasses.dataclass(frozen=True)
class HierarchyDiscrepancy:
    """One belief whose brands' own evidence does not add up to the portfolio's."""

    attribute: str
    value: str
    global_successes: float
    global_failures: float
    asset_successes: float
    asset_failures: float


def audit_hierarchy(conn: psycopg.Connection) -> tuple[HierarchyDiscrepancy, ...]:
    """
    Every belief where sum(brand own evidence) != the portfolio's own evidence.

    The invariant the fold and the backfill both promise: each scored post is
    counted once at its brand and once at the portfolio. Empty means it holds.
    Before the backfill has run this lists every global belief, which is the
    truth about that moment, not a fault.
    """
    rows = conn.execute(
        "SELECT COALESCE(g.attribute, a.attribute), COALESCE(g.value, a.value), "
        "COALESCE(g.alpha - g.prior_alpha, 0), COALESCE(g.beta - g.prior_beta, 0), "
        "COALESCE(a.s, 0), COALESCE(a.f, 0) "
        "FROM (SELECT attribute, value, alpha, beta, prior_alpha, prior_beta "
        "      FROM posteriors WHERE scope = 'global') g "
        "FULL OUTER JOIN ("
        "  SELECT attribute, value, SUM(alpha - prior_alpha) AS s, "
        "         SUM(beta - prior_beta) AS f "
        "    FROM posteriors WHERE scope = 'asset' "
        "   GROUP BY attribute, value"
        ") a ON a.attribute = g.attribute AND a.value = g.value "
        "ORDER BY 1, 2"
    ).fetchall()
    return tuple(
        HierarchyDiscrepancy(
            attribute=str(attribute),
            value=str(value),
            global_successes=float(gs),
            global_failures=float(gf),
            asset_successes=float(as_),
            asset_failures=float(af),
        )
        for attribute, value, gs, gf, as_, af in rows
        if not (math.isclose(float(gs), float(as_)) and math.isclose(float(gf), float(af)))
    )


def asset_belief_keys(
    conn: psycopg.Connection, asset_id: int
) -> tuple[tuple[str, str], ...]:
    """
    Which beliefs a brand holds a row for, as (attribute, value) -- keys only.

    No statistical column is read here: the learning stage walks these keys and
    reads each belief through `read_pooled_posterior`, so the numbers still come
    from the one typed reader.
    """
    rows = conn.execute(
        "SELECT attribute, value FROM posteriors "
        "WHERE scope = 'asset' AND asset_id = %s ORDER BY attribute, value",
        (asset_id,),
    ).fetchall()
    return tuple((str(attribute), str(value)) for attribute, value in rows)


def global_belief_keys(conn: psycopg.Connection) -> tuple[tuple[str, str], ...]:
    """The portfolio-level twin of `asset_belief_keys`: keys only, no statistics."""
    rows = conn.execute(
        "SELECT attribute, value FROM posteriors "
        "WHERE scope = 'global' ORDER BY attribute, value"
    ).fetchall()
    return tuple((str(attribute), str(value)) for attribute, value in rows)


def asset_belief_keys_for(
    conn: psycopg.Connection, attributes: Sequence[str]
) -> tuple[tuple[int, str, str], ...]:
    """
    Every brand's belief keys for some attributes, as (asset_id, attribute,
    value) -- keys only, `asset_belief_keys`' contract across all brands.
    Family pooling (2026-11-25) uses it to find unmapped labels and to walk
    beliefs for the before/after preview.
    """
    rows = conn.execute(
        "SELECT asset_id, attribute, value FROM posteriors "
        "WHERE scope = 'asset' AND attribute = ANY(%s) "
        "ORDER BY asset_id, attribute, value",
        (list(attributes),),
    ).fetchall()
    return tuple((int(a), str(attr), str(v)) for a, attr, v in rows)


def family_member_own_counts(
    conn: psycopg.Connection,
) -> tuple[tuple[str, str, int, str, float, float, int], ...]:
    """
    Each family member's OWN evidence (prior subtracted) for the coherence
    report (`learning.families.family_coherence`, operator 2026-11-25):
    (attribute, family, asset_id, value, own_successes, own_failures, n_obs).

    Own counts only -- no blended alpha/beta and no posterior_prob leave this
    module (REQ-006). Labels with a NULL family are not members.
    """
    rows = conn.execute(
        "SELECT f.attribute, f.family, f.asset_id, f.value, "
        "       p.alpha - p.prior_alpha, p.beta - p.prior_beta, p.n_obs "
        "FROM attribute_families f JOIN posteriors p "
        "  ON p.scope = 'asset' AND p.asset_id = f.asset_id "
        " AND p.attribute = f.attribute AND p.value = f.value "
        "WHERE f.family IS NOT NULL ORDER BY 1, 2, 3, 4"
    ).fetchall()
    return tuple(
        (str(attr), str(fam), int(a), str(v), float(s), float(f), int(n))
        for attr, fam, a, v, s, f, n in rows
    )


def backfill_asset_level(
    conn: psycopg.Connection,
    tallies: Mapping[tuple[int, str, str], tuple[int, int]],
) -> int:
    """
    Write the brand rows for history the portfolio already holds. ONCE.

    `tallies` maps (asset_id, attribute, value) -> (successes, failures),
    re-counted by `ops/backfill_asset_posteriors.py` from the folded
    publications. Only the asset level is written: the global rows already
    contain this evidence, and adding it there again is the double count the
    fold ledger exists to prevent.

    A ONE-WAY DOOR like `seed_prior`: refuses (`BackfillRefused`) if ANY asset
    row already exists, because a second backfill -- or a backfill after the
    per-brand fold has started writing -- adds the same posts to a brand twice
    and nothing on the row records it. Plain INSERTs, no ON CONFLICT, so a
    concurrent writer turns into an integrity error rather than a merge. One
    transaction: all brands or none. Zero tallies write no row (missing is not
    zero). Returns the number of rows written.
    """
    for (asset_id, attribute, value), (successes, failures) in tallies.items():
        if successes < 0 or failures < 0:
            raise ValueError(
                f"tally for asset {asset_id} {attribute}={value!r} is "
                f"({successes}, {failures}); counts cannot be negative."
            )
    with conn.transaction():
        existing = conn.execute(
            "SELECT count(*) FROM posteriors WHERE scope = 'asset'"
        ).fetchone()[0]
        if existing:
            raise BackfillRefused(
                f"{existing} asset-level posterior rows already exist. The "
                f"backfill writes a brand's history exactly once, before the "
                f"per-brand fold has written anything; running it now would "
                f"count those posts twice."
            )
        written = 0
        for (asset_id, attribute, value), (successes, failures) in sorted(
            tallies.items()
        ):
            if successes + failures == 0:
                continue
            conn.execute(
                "INSERT INTO posteriors "
                "(scope, asset_id, attribute, value, alpha, beta, n_obs, "
                "prior_source, prior_alpha, prior_beta) "
                "VALUES ('asset', %s, %s, %s, %s, %s, %s, %s, 1, 1)",
                (
                    asset_id,
                    attribute,
                    value,
                    1.0 + successes,
                    1.0 + failures,
                    successes + failures,
                    PRIOR_SOURCE_UNINFORMATIVE,
                ),
            )
            written += 1
        return written


# ---------------------------------------------------------------------------
# The confidence signal, and the bandit callable Phase 5's seam takes
# ---------------------------------------------------------------------------
#
# `strategy/allocator.py:458` accepts `bandit: Callable[[Mapping[str, str]],
# Any]`, calls it once per already-designed combination, and sorts the week
# LEAST-CONFIDENT FIRST into slots whose COUNT was fixed before the callable was
# ever built. That count is REQ-012's substance and this module must not be able
# to touch it -- which is why what crosses the boundary is a callable returning a
# scalar, and not a function that plans a week.
#
# Why this is NOT Thompson sampling, though the roadmap says those words:
# 06-RESEARCH A5 measured the mismatch against the seam's actual contract. A
# classical Thompson draw is a stochastic mechanism for CHOOSING an arm, not a
# stable confidence scalar; a single draw from a thin posterior can land
# anywhere in its wide interval and read as more confident than a mature arm's
# draw that week. Feeding that here would shuffle which combinations explore
# from week to week with no auditable reason, and an operator reading
# `strategy.calendar_built` could never reconstruct why. The seam wants a
# RANKING. So this returns the posterior's SHAPE.
#
# The aggregation rule -- MINIMUM own-`n_obs` across the combination's
# constituent attribute-value beliefs -- is CLAUDE'S DISCRETION per
# 06-RESEARCH A5's recommendation, and is flagged in 06-03-SUMMARY for operator
# review. The argument for the minimum: a combination is only as evidenced as
# its least-evidenced attribute, and REQ-005 frames evidence per attribute. A
# mean would let one heavily-evidenced attribute carry two nobody has data on.


def probability_of_best(params: Sequence[tuple[float, float]], *, grid: int = 1000) -> list[float]:
    """
    P(level i has the highest success rate), for independent Beta(a, b) beliefs.

    P_i = integral of f_i(x) * prod_{j != i} F_j(x) dx, on a fixed midpoint grid.
    DETERMINISTIC on purpose: Thompson sampling was rejected for this module
    because a draw cannot be audited (see ConfidenceBandit), and the same
    numbers in must give the same week out. Normalized to sum to 1.
    """
    if not params:
        return []
    xs = [(k + 0.5) / grid for k in range(grid)]
    logs = [math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) for a, b in params]
    pdf = [[math.exp(c + (a - 1) * math.log(x) + (b - 1) * math.log1p(-x)) for x in xs]
           for (a, b), c in zip(params, logs)]
    cdf = [[_regularized_incomplete_beta(a, b, x) for x in xs] for a, b in params]
    out = []
    for i in range(len(params)):
        total = 0.0
        for k in range(grid):
            prod = pdf[i][k]
            for j in range(len(params)):
                if j != i:
                    prod *= cdf[j][k]
            total += prod
        out.append(total / grid)
    norm = sum(out)
    return [v / norm for v in out] if norm > 0 else [1.0 / len(params)] * len(params)


@dataclasses.dataclass(frozen=True)
class TiltLevel:
    """One level's standing in the tilt. Never collapsed to a bool (REQ-006)."""

    level: str
    n_obs: int
    mean: float | None
    ci_low: float | None
    ci_high: float | None
    threshold_met: bool
    p_best: float | None
    share: float


def exploit_tilt_shares(
    conn: psycopg.Connection,
    *,
    asset_id: int,
    levels_by_column: Mapping[str, Sequence[str]],
    genres: Mapping[int, str | None],
    strength: float,
    max_level_share: float,
    min_share_of_even: float,
    precision: tuple[float, float] | None = None,
) -> dict[str, tuple[TiltLevel, ...]]:
    """
    Target exploit-slot shares per column for one brand (operator 2026-11-22).

    REQ-005 decides who may move: only levels whose OWN evidence clears the bar
    (`evidence_verdict(...).threshold_met`, prior subtracted) are eligible.
    Every other level keeps EXACTLY its even share 1/L -- nothing unmeasured is
    starved. The eligible levels share their combined even mass, each getting
    (1-strength)*even + strength*P(best among the eligible)*mass, then clamped
    to [min_share_of_even*even, max_level_share] and renormalized. A column
    with fewer than two eligible levels is returned all-even: a lone proven
    level has nothing measured to win against.

    Read through `read_pooled_posterior`, the brand's one typed reader, so the
    numbers here are the same ones the playbook shows.
    """
    from learning.evidence import evidence_verdict, own_evidence
    from learning.families import family_map

    families = family_map(conn)  # once per brand, not per level
    shares: dict[str, tuple[TiltLevel, ...]] = {}
    for column, levels in levels_by_column.items():
        levels = [str(v) for v in levels]
        if not levels:
            continue
        even = 1.0 / len(levels)
        info: dict[str, dict[str, Any]] = {}
        for value in levels:
            pooled = read_pooled_posterior(
                conn, asset_id=asset_id, attribute=column, value=value,
                genres=genres, families=families,
            )
            if pooled is None:
                info[value] = {"n": 0, "rec": None, "met": False, "ci": (None, None)}
                continue
            rec = pooled.record
            try:
                verdict = evidence_verdict(
                    own_evidence(rec), kpi="composite_score", precision=precision
                )
                met = verdict.threshold_met is True
            except Exception:  # noqa: BLE001 -- unset precision: nobody is eligible
                met = False
            low, high = credible_interval(rec.alpha, rec.beta, level=0.9)
            info[value] = {"n": int(rec.n_obs), "rec": rec, "met": met, "ci": (low, high)}

        eligible = [v for v in levels if info[v]["met"]]
        share = {v: even for v in levels}
        p_best: dict[str, float] = {}
        if len(eligible) >= 2:
            pb = probability_of_best(
                [(info[v]["rec"].alpha, info[v]["rec"].beta) for v in eligible]
            )
            p_best = dict(zip(eligible, pb))
            mass = even * len(eligible)
            raw = {v: (1 - strength) * even + strength * p_best[v] * mass for v in eligible}
            low_cap, high_cap = min_share_of_even * even, max(max_level_share, even)
            for _ in range(20):                         # clamp, renormalize, repeat
                clamped = {v: min(high_cap, max(low_cap, raw[v])) for v in eligible}
                total = sum(clamped.values())
                raw = {v: clamped[v] * mass / total for v in eligible}
                if all(low_cap - 1e-9 <= raw[v] <= high_cap + 1e-9 for v in eligible):
                    break
            share.update(raw)
        shares[column] = tuple(
            TiltLevel(
                level=v,
                n_obs=info[v]["n"],
                mean=(info[v]["rec"].mean if info[v]["rec"] is not None else None),
                ci_low=info[v]["ci"][0],
                ci_high=info[v]["ci"][1],
                threshold_met=bool(info[v]["met"]),
                p_best=p_best.get(v),
                share=share[v],
            )
            for v in levels
        )
    return shares


def reset_posteriors_for_rescore(conn: psycopg.Connection) -> int:
    """
    Return every belief to its prior, keeping the row. Returns rows reset.

    The re-score's other half (operator, 2026-11-22). `update_posterior` only
    ever ADDS, so beliefs folded from contaminated scores cannot be corrected by
    folding clean ones on top -- the old counts stay inside. Resetting to the
    STORED prior (`prior_alpha`, `prior_beta`, n_obs 0) rather than deleting
    keeps any seeded prior (REQ-006: n_obs is own observations only, never the
    prior) and keeps the row ids the playbook history points at.

    The caller MUST clear the fold ledger in the same transaction and refold,
    or the ledger and the counts disagree -- `ops/rescore_history.py` does both
    and audits the hierarchy before committing.
    """
    return conn.execute(
        "UPDATE posteriors SET alpha = COALESCE(prior_alpha, 1.0), "
        "beta = COALESCE(prior_beta, 1.0), n_obs = 0, updated_at = now()"
    ).rowcount


class ConfidenceBandit:
    """
    The callable Phase 5's seam takes, plus a record of what it actually did.

    Callable rather than a closure so the caller can ask, afterwards, whether
    the ranking MEANT anything -- `strategy/allocator.py:341` degrades silently
    when a bandit declines (IN-05, Phase 5's recorded decision), and that
    silence is threat T-06-13: a bandit that answered the same number for every
    combination every week is design order wearing a bandit's name, and nothing
    in the calendar output would say so. This class is that record; the caller
    tier surfaces it.

    NEVER RAISES on a missing belief. Today `posteriors` is empty, so every
    lookup misses, and an exception would be caught by `_rank_by_confidence` and
    reported as a decline -- indistinguishable from a real outage. A missing
    belief answers `0.0`: least confident, explores first, which is the correct
    treatment of an unlearned combination rather than a fallback.

    The per-instance cache is deliberate and scoped to one run: a week's ranking
    should be computed against one consistent read of the table, not against
    rows that might move between the third combination and the ninth.
    """

    def __init__(
        self,
        conn: psycopg.Connection,
        *,
        scope: str = CONFIDENCE_SCOPE,
        asset_id: int | None = None,
    ):
        # A brand's bandit (`scope='asset'`) reads that brand's OWN row n_obs,
        # never the pooled mass -- T-06-11 at the asset level: another brand's
        # posts must not make this brand's combination look evidenced.
        _require_key(scope, asset_id)
        self._conn = conn
        self._scope = scope
        self._asset_id = asset_id
        self._cache: dict[tuple[str, str], int | None] = {}
        self._scores: set[float] = set()
        #: Combinations scored since the last `start_week`.
        self.calls = 0
        #: Constituent lookups since the last `start_week` that found a belief.
        self.posteriors_found = 0

    def _own_n_obs(self, attribute: str, value: str) -> int | None:
        key = (attribute, value)
        if key not in self._cache:
            record = read_posterior(
                self._conn,
                scope=self._scope,
                attribute=attribute,
                value=value,
                asset_id=self._asset_id,
            )
            self._cache[key] = None if record is None else record.n_obs
        found = self._cache[key]
        # Counted on every LOOKUP, cached or not, because the counter is
        # per-week and the cache is per-run: counting only cache misses would
        # report the second channel of a run as having consulted no beliefs.
        if found is not None:
            self.posteriors_found += 1
        return found

    def __call__(self, combination: Mapping[str, str]) -> float:
        self.calls += 1
        counts: list[int] = []
        for attribute, value in combination.items():
            # A still's `story_type` is `none`: not a level, never a belief
            # (`learning.scoring._belief_attributes`). Scored on the rest, so
            # images rank exactly as they did before the column existed.
            if attribute == "story_type" and str(value) in NON_LEVELS:
                continue
            found = self._own_n_obs(str(attribute), str(value))
            if found is None:
                counts = [0]
                break
            counts.append(found)
        score = float(min(counts)) if counts else 0.0
        self._scores.add(score)
        return score

    def start_week(self) -> None:
        """
        Reset the per-WEEK record; keep the per-RUN read cache.

        A run plans one week per channel and the caller reports the outcome per
        channel, so a cumulative `calls` would say "the bandit answered 30
        times" about a ten-slot week. The CACHE is deliberately not cleared:
        every week in one run should be ranked against the same read of the
        table, or two channels planned seconds apart could be ranked against
        different beliefs for no reason anybody could reconstruct.
        """
        self._scores = set()
        self.calls = 0
        self.posteriors_found = 0

    @property
    def outcome(self) -> str:
        """
        `not_consulted` | `declined` | `ranked` -- what the week actually got.

        `declined` covers BOTH the empty-database case and a week where every
        combination scored the same: in either case the sort is stable, the
        result is design order, and calling that "ranked" would overstate what
        the learning loop contributed. The distinction is deliberately about
        DISCRIMINATION rather than about whether the callable answered.
        """
        if self.calls == 0:
            return "not_consulted"
        if len(self._scores) <= 1:
            return "declined"
        return "ranked"

    def as_output(self) -> dict[str, Any]:
        """The record, shaped for a stage's `output_json`."""
        return {
            "outcome": self.outcome,
            "calls": self.calls,
            "posteriors_found": self.posteriors_found,
            "distinct_scores": len(self._scores),
            "scope": self._scope,
            "belief_asset_id": self._asset_id,
        }


def confidence_signal(
    conn: psycopg.Connection,
    combination: Mapping[str, str],
    *,
    scope: str = CONFIDENCE_SCOPE,
    asset_id: int | None = None,
) -> float:
    """
    The MINIMUM own-`n_obs` across a combination's attribute beliefs.

    `0.0` when any constituent has no belief at all, and `0.0` for an empty
    combination -- least confident in both cases, which is what an unlearned
    combination is.

    Reads `n_obs` and NOTHING ELSE. Not `alpha`, not `beta`, not
    `prior_alpha`/`prior_beta`: a competitor-seeded belief carries real mass in
    the Beta parameters and zero own observations, and if this function read
    that mass a confident third-party prior would make a combination read as
    evidenced. That is threat T-06-11 on the confidence path.
    """
    return ConfidenceBandit(conn, scope=scope, asset_id=asset_id)(combination)


def make_confidence_bandit(
    conn: psycopg.Connection,
    *,
    scope: str = CONFIDENCE_SCOPE,
    asset_id: int | None = None,
) -> ConfidenceBandit:
    """
    Build the callable for one run. See `ConfidenceBandit` for the contract.
    """
    return ConfidenceBandit(conn, scope=scope, asset_id=asset_id)
