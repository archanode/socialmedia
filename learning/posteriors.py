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

Every proof of this module runs against CONSTRUCTED rows. Production holds zero
`posteriors` rows and zero `post_scores` rows (verified 2026-09-06). Nothing
here has ever been exercised against a measured observation.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import math
from collections.abc import Mapping
from typing import Any

import psycopg

from config.settings import get_competitor_prior_weight, get_pooling_shrinkage_k

__all__ = [
    "PosteriorRecord",
    "PoolingUnmeasurable",
    "PriorAlreadySeeded",
    "PriorTooStrong",
    "ShrunkRate",
    "PRIOR_SOURCES",
    "PRIOR_SOURCE_COMPETITOR",
    "PRIOR_SOURCE_UNINFORMATIVE",
    "POSTERIOR_SCOPES",
    "SCOPE_CHAIN",
    "confidence_signal",
    "credible_interval",
    "make_confidence_bandit",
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
PRIOR_SOURCES: tuple[str, ...] = (
    PRIOR_SOURCE_UNINFORMATIVE,
    PRIOR_SOURCE_COMPETITOR,
)

#: `posteriors.scope`, migration 002's closed vocabulary.
POSTERIOR_SCOPES: tuple[str, ...] = ("global", "platform", "channel")

#: The same three scopes as a HIERARCHY, narrowest first.
#:
#: `POSTERIOR_SCOPES` is a vocabulary and says nothing about which contains
#: which; pooling needs the containment order and it is written down once, here,
#: rather than re-derived at each site that walks upward. A test asserts the two
#: hold the same members, so adding a scope to the CHECK without placing it in
#: the hierarchy is a red test rather than a level nothing pools toward.
SCOPE_CHAIN: tuple[str, ...] = ("channel", "platform", "global")

#: Where `confidence_signal` looks for a combination's attribute beliefs.
#:
#: `posteriors` has `scope` but NO channel or platform key (06-01-SUMMARY
#: records this as a deferred item), so a channel-scoped belief has nowhere to
#: record WHICH channel it is about and every writer in this system today writes
#: `scope='global'`. Defaulting the signal to anything else would read a level
#: that structurally cannot be populated per channel yet.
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
    )


def read_posterior(
    conn: psycopg.Connection, *, scope: str, attribute: str, value: str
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
    """
    row = conn.execute(
        "SELECT id, scope, attribute, value, alpha, beta, n_obs, "
        "prior_source, prior_alpha, prior_beta, updated_at FROM posteriors "
        "WHERE scope = %s AND attribute = %s AND value = %s "
        "ORDER BY id LIMIT 1",
        (scope, attribute, value),
    ).fetchone()
    return None if row is None else _row_to_record(row)


def _require_scope(scope: str) -> str:
    if scope not in POSTERIOR_SCOPES:
        raise ValueError(
            f"scope {scope!r} is not one of {list(POSTERIOR_SCOPES)} "
            f"(migration 002's CHECK). A free-string scope is a belief filed "
            f"under a level nothing will ever reconcile against."
        )
    return scope


def update_posterior(
    conn: psycopg.Connection,
    *,
    scope: str,
    attribute: str,
    value: str,
    successes: int,
    failures: int,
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
    """
    _require_scope(scope)
    if successes < 0 or failures < 0:
        raise ValueError(
            f"successes and failures are counts of observations; got "
            f"successes={successes!r}, failures={failures!r}. A negative count "
            f"would un-observe something that happened."
        )

    with conn.transaction():
        existing = conn.execute(
            "SELECT id, scope, attribute, value, alpha, beta, n_obs, "
            "prior_source, prior_alpha, prior_beta, updated_at FROM posteriors "
            "WHERE scope = %s AND attribute = %s AND value = %s FOR UPDATE",
            (scope, attribute, value),
        ).fetchone()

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
                "ON CONFLICT (scope, attribute, value) DO UPDATE SET "
                "alpha = posteriors.alpha + %s, "
                "beta = posteriors.beta + %s, "
                "n_obs = posteriors.n_obs + %s, "
                "updated_at = now() "
                "RETURNING id, scope, attribute, value, alpha, beta, n_obs, "
                "prior_source, prior_alpha, prior_beta, updated_at",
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
            "prior_source, prior_alpha, prior_beta, updated_at",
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
    """
    _require_scope(scope)
    if source not in PRIOR_SOURCES:
        raise ValueError(
            f"prior source {source!r} is not one of {list(PRIOR_SOURCES)} "
            f"(migration 014's CHECK)."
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
            "ON CONFLICT (scope, attribute, value) DO NOTHING "
            "RETURNING id, scope, attribute, value, alpha, beta, n_obs, "
            "prior_source, prior_alpha, prior_beta, updated_at",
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
            "WHERE scope = %s AND attribute = %s AND value = %s "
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
    scope: str = "channel",
    parent_scope: str | None = None,
    k: float | None = None,
) -> ShrunkRate:
    """
    REQ-022's partial pooling: a thin belief borrows strength from its parent.

    Walks `SCOPE_CHAIN` upward from `scope` to the first level that actually
    holds a belief, unless `parent_scope` names one. The walk matters because
    `posteriors` has no platform-scoped writer today: requiring the middle level
    would make pooling refuse on the shape production actually has, and
    hard-coding `global` would silently ignore a platform belief the moment one
    is written.

    Refuses (`PoolingUnmeasurable`) rather than returning a plausible number --
    see that exception for the three cases and the precedent.
    """
    _require_scope(scope)
    candidates = _parent_candidates(scope, parent_scope)
    resolved_k = _resolve_k(k)

    child = read_posterior(conn, scope=scope, attribute=attribute, value=value)
    if child is None:
        raise PoolingUnmeasurable(
            f"no belief exists at scope {scope!r} for {attribute}={value!r}, "
            f"so there is no rate to shrink. A missing row is not a rate of "
            f"zero and not the pool: it is the absence of a belief."
        )

    parent: PosteriorRecord | None = None
    for candidate in candidates:
        parent = read_posterior(
            conn, scope=candidate, attribute=attribute, value=value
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

    def __init__(self, conn: psycopg.Connection, *, scope: str = CONFIDENCE_SCOPE):
        _require_scope(scope)
        self._conn = conn
        self._scope = scope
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
                self._conn, scope=self._scope, attribute=attribute, value=value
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
        }


def confidence_signal(
    conn: psycopg.Connection,
    combination: Mapping[str, str],
    *,
    scope: str = CONFIDENCE_SCOPE,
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
    return ConfidenceBandit(conn, scope=scope)(combination)


def make_confidence_bandit(
    conn: psycopg.Connection, *, scope: str = CONFIDENCE_SCOPE
) -> ConfidenceBandit:
    """
    Build the callable for one run. See `ConfidenceBandit` for the contract.
    """
    return ConfidenceBandit(conn, scope=scope)
