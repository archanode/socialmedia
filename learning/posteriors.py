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

Thin on purpose
-----------------
Plan 06-01 is a tracer. There is no hierarchical shrinkage here, no confidence
signal for `strategy.allocator`'s bandit seam, and no evidence-threshold check:
06-03 widens THIS module with pooling, 06-02 owns sufficiency. That is a
functionality gap, not an architectural one -- the seams those plans need
(provenance columns, a typed record, one writer) exist from day one.

Every proof of this module runs against CONSTRUCTED rows. Production holds zero
`posteriors` rows and zero `post_scores` rows (verified 2026-09-06). Nothing
here has ever been exercised against a measured observation.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import math
from typing import Any

import psycopg

from config.settings import get_competitor_prior_weight

__all__ = [
    "PosteriorRecord",
    "PriorAlreadySeeded",
    "PriorTooStrong",
    "PRIOR_SOURCES",
    "PRIOR_SOURCE_COMPETITOR",
    "PRIOR_SOURCE_UNINFORMATIVE",
    "POSTERIOR_SCOPES",
    "credible_interval",
    "read_posterior",
    "seed_prior",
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
    """
    row = conn.execute(
        "SELECT id, scope, attribute, value, alpha, beta, n_obs, "
        "prior_source, prior_alpha, prior_beta, updated_at FROM posteriors "
        "WHERE scope = %s AND attribute = %s AND value = %s",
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
    migration 002 defaults to, `prior_source='uninformative'`. There is no
    `ON CONFLICT` clause because `posteriors` has no unique constraint on
    (scope, attribute, value) -- only a lookup index -- so the read-then-write
    runs inside one transaction rather than pretending a constraint exists.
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
            row = conn.execute(
                "INSERT INTO posteriors "
                "(scope, attribute, value, alpha, beta, n_obs, prior_source, "
                "prior_alpha, prior_beta) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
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
        existing = conn.execute(
            "SELECT id, prior_source, prior_alpha, prior_beta FROM posteriors "
            "WHERE scope = %s AND attribute = %s AND value = %s FOR UPDATE",
            (scope, attribute, value),
        ).fetchone()
        if existing is not None:
            raise PriorAlreadySeeded(
                f"a posterior already exists for ({scope}, {attribute}, "
                f"{value!r}) with prior_source={existing[1]!r} and seed "
                f"({existing[2]}, {existing[3]}). A prior is initialized once "
                f"and never re-blended: a second seed folds the same "
                f"third-party evidence in twice and leaves nothing on the row "
                f"recording that it happened."
            )

        row = conn.execute(
            "INSERT INTO posteriors "
            "(scope, attribute, value, alpha, beta, n_obs, prior_source, "
            "prior_alpha, prior_beta) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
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
        ).fetchone()
        return _row_to_record(row)
