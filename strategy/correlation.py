"""
REQ-021's pairwise attribute-correlation audit: Cramer's V over a planned window.

What this module is for
-------------------------
`strategy/allocator.py` ENFORCES decorrelation at construction time. This module
MEASURES it, from the rows that were actually written. The split is deliberate
and it is the responsibility map 05-RESEARCH sets out: enforcement that depends
on an audit is enforcement that happens after the calendar exists, and by then
the slots are planned. The audit is evidence, not a gate on construction.

The statistic, and why this one
---------------------------------
Cramer's V, the classical (uncorrected) definition:

    chi2 = SUM over cells of (observed - expected)^2 / expected
    V    = sqrt( chi2 / (n * (min(rows, cols) - 1)) )

with `expected = row_total * col_total / n` under independence. Source: Cramer,
*Mathematical Methods of Statistics* (1946), §21.9 -- the standard textbook
form, and the one every statistics package implements as the unbiased-correction
default OFF. Bounded [0, 1]: 0 is independence, 1 is a perfect functional
relationship between the two attributes.

A chi-squared p-value was the obvious alternative and is the wrong instrument
here. A p-value answers "is there SOME association" and marches towards zero
with sample size even for a trivial effect, so a ceiling expressed as a p-value
would get harder to satisfy every quarter purely because the calendar grew. V is
an effect size: it is what a sentence like "stays below the defined ceiling" can
actually mean.

Small-table caveats, stated because they bite here
-----------------------------------------------------
* V is biased UPWARD in small samples -- with few observations per cell, chi2
  picks up noise. A quarter of 4-post weeks is 52 observations spread over a 3x3
  table, which is thin. Bias-corrected V (Bergsma 2013) exists and is not used:
  it would silently change the meaning of a ceiling number an operator chose
  against the classical definition. The correction belongs with the decision to
  adopt it, not smuggled in beneath one.
* V is invariant under permutation of rows or columns and under transposition,
  because chi2 and min(r, c) both are. So a bug that merely reorders or swaps
  the axes of a CORRECT table is undetectable by this statistic -- a fact worth
  writing down, because it disqualifies the transpose test somebody will
  eventually propose as a check on the contingency builder.
* A table with a single row or a single column has `min(r, c) - 1 == 0`. There
  is no association to measure and the formula divides by zero. That REFUSES
  (`AssociationUnmeasurable`) rather than returning 0.0: an unmeasurable
  association is not an absent one, and 0.0 would read to every downstream
  consumer as "these attributes are independent", which is a claim nobody made.
  Same shape, same reason, as `research.velocity.VelocityUnmeasurable`.

No scipy, and why that is not laziness
----------------------------------------
The tables here are 2x2 to 3x3 over closed vocabularies of 2-8 levels. The
formula above is nine lines of arithmetic with a citable source and a test
pinning it to a hand-computed value. `scipy` exists for problems two orders of
magnitude larger; adding it would put a 30MB numerical stack behind a governance
check, and it would go through the dependency legitimacy gate to do it.

The ceiling is the operator's, and today there isn't one
-----------------------------------------------------------
`audit_calendar_correlation` takes an explicit `ceiling` or resolves
`config.settings.get_pairwise_correlation_ceiling()`, which RAISES while
`pairwise_correlation_ceiling` is null in `config/invariants.yaml` -- and it is
null today. Nothing in this module compares a correlation against a numeric
literal, and `tests/test_correlation_audit.py` scans the whole `strategy/`
package with an AST walk to keep it that way. 0.3 appears in this repository
only as prose, in the invariants comment, labelled `[ASSUMED]`.

The window is the CALLER's, and it is not a research window
--------------------------------------------------------------
`start` and `end` are passed in as an explicit half-open [start, end) over
`content_items.planned_for`. Not defaulted to 90 days: `research/scoring.py`'s
`WINDOW_DAYS` is a trailing lookback over competitor posts that already
happened, and this is a forward design cycle over slots being planned. They are
different concepts that happen to be about a quarter long, and 05-RESEARCH flags
conflating them as a live trap.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import itertools
import math
from typing import Any, Iterable, Mapping, Sequence

from config.settings import (
    CorrelationCeilingNotConfigured,
    get_pairwise_correlation_ceiling,
)

__all__ = [
    "CATEGORICAL_COLUMNS",
    "AttributeValueMissing",
    "AssociationUnmeasurable",
    "ContingencyTable",
    "CorrelationAudit",
    "CorrelationCeilingNotConfigured",
    "PairCorrelation",
    "UnknownAttributeLevel",
    "attribute_pairs",
    "audit_calendar_correlation",
    "contingency_table",
    "cramers_v",
]

#: The six CATEGORICAL `content_attributes` columns, in schema order.
#:
#: `uses_trend_audio` and `template_id` are excluded on the same grounds
#: `ChannelVocabulary` excludes them: the first is a boolean with no vocabulary
#: and the second is an identifier, not a category. Six choose two is 15 pairs.
CATEGORICAL_COLUMNS: tuple[str, ...] = (
    "hook_type",
    "format",
    "topic_cluster",
    "cta_type",
    "length_bucket",
    "time_block",
)


class AssociationUnmeasurable(Exception):
    """
    No association could be measured from the table actually supplied.

    Carries a stable `reason` slug so refusals are countable, not merely
    readable -- `research.velocity.VelocityUnmeasurable`'s contract, reused
    because the failure has the same shape: a number that cannot honestly be
    produced must not be replaced by a plausible one.
    """

    def __init__(self, reason: str, message: str) -> None:
        super().__init__(message)
        self.reason = reason


class UnknownAttributeLevel(ValueError):
    """
    An observation carried a level the declared vocabulary does not contain.

    Refused rather than bucketed. A builder that quietly folded unknown values
    into an existing cell -- `index.get(value, 0)` is the one-character version
    of this bug -- would keep `n` intact and scramble the joint distribution,
    which is precisely the failure mode a passing audit cannot distinguish from
    a genuinely balanced calendar.
    """


class AttributeValueMissing(ValueError):
    """
    A `content_attributes` row in the window has NULL in a categorical column.

    The columns are nullable in §B5 and `strategy.allocator` always writes all
    six, so a NULL means the row came from somewhere else. Dropping those rows
    per pair would give each pair a different `n` and make the 15 numbers
    non-comparable; treating NULL as a level would invent one. Refuse.
    """


@dataclasses.dataclass(frozen=True)
class ContingencyTable:
    """One pair's joint counts, with the level ordering that produced them."""

    row_attribute: str
    column_attribute: str
    row_levels: tuple[str, ...]
    column_levels: tuple[str, ...]
    counts: tuple[tuple[int, ...], ...]

    @property
    def n(self) -> int:
        return sum(sum(row) for row in self.counts)


@dataclasses.dataclass(frozen=True)
class PairCorrelation:
    """
    What the audit measured for one pair -- including when it could not.

    `value` is None exactly when `unmeasurable` is set. A pair carrying both a
    number and a reason, or neither, is a bug in this module.
    """

    row_attribute: str
    column_attribute: str
    n: int
    value: float | None = None
    unmeasurable: str | None = None

    @property
    def pair(self) -> tuple[str, str]:
        return (self.row_attribute, self.column_attribute)


@dataclasses.dataclass(frozen=True)
class CorrelationAudit:
    """
    Every pair's measurement, the ceiling it was judged against, and the window.

    Deliberately NOT a bare bool. A pass with no evidence is unrepudiable in the
    wrong direction (T-05-08): six months later nobody can tell whether the
    audit measured 0.02 across the board or 0.29 on every pair and squeaked
    under. The per-pair values are the record.
    """

    asset_id: int
    start: dt.datetime
    end: dt.datetime
    ceiling: float
    items: int
    pairs: tuple[PairCorrelation, ...]

    @property
    def measured(self) -> tuple[PairCorrelation, ...]:
        return tuple(p for p in self.pairs if p.value is not None)

    @property
    def offenders(self) -> tuple[PairCorrelation, ...]:
        """Pairs at or above the ceiling. 'Below' in REQ-021 is strict."""
        return tuple(p for p in self.measured if p.value is not None
                     and p.value >= self.ceiling)

    @property
    def unmeasurable(self) -> tuple[PairCorrelation, ...]:
        return tuple(p for p in self.pairs if p.unmeasurable is not None)

    @property
    def worst(self) -> PairCorrelation | None:
        measured = self.measured
        if not measured:
            return None
        return max(measured, key=lambda p: p.value or 0.0)

    @property
    def passed(self) -> bool:
        """
        A pass is a positive claim that all 15 pairs were checked and cleared.

        So an unmeasurable pair fails it. That is not the same failure as a
        confound -- `offenders` and `unmeasurable` say which -- but it is not a
        pass either, because a pair nobody could measure is a pair nobody
        checked, and REQ-021's claim is about all of them.
        """
        return not self.offenders and not self.unmeasurable

    def describe(self) -> str:
        """One line per offending or unmeasurable pair, for an event payload."""
        parts = [
            f"{p.row_attribute} x {p.column_attribute} = {p.value:.4f} "
            f">= {self.ceiling}"
            for p in self.offenders
        ]
        parts += [
            f"{p.row_attribute} x {p.column_attribute} unmeasurable "
            f"({p.unmeasurable})"
            for p in self.unmeasurable
        ]
        return "; ".join(parts) or "all pairs below the ceiling"


def attribute_pairs(
    columns: Sequence[str] = CATEGORICAL_COLUMNS,
) -> tuple[tuple[str, str], ...]:
    """The 15 unordered column pairs, in a stable order."""
    return tuple(itertools.combinations(columns, 2))


def contingency_table(
    observations: Iterable[Mapping[str, str]],
    *,
    row_attribute: str,
    column_attribute: str,
    row_levels: Sequence[str] | None = None,
    column_levels: Sequence[str] | None = None,
) -> ContingencyTable:
    """
    Tally one pair's joint counts.

    Level orderings may be supplied (the declared vocabulary) or derived from
    what was observed. Supplying them is stricter: a value outside the declared
    list is then refused instead of quietly becoming a new level.
    """
    rows = [dict(observation) for observation in observations]
    for observation in rows:
        for attribute in (row_attribute, column_attribute):
            if observation.get(attribute) is None:
                raise AttributeValueMissing(
                    f"an observation has no value for {attribute!r}: "
                    f"{observation!r}"
                )

    declared_rows = row_levels is not None
    declared_columns = column_levels is not None
    resolved_rows = tuple(
        row_levels
        if row_levels is not None
        else sorted({observation[row_attribute] for observation in rows})
    )
    resolved_columns = tuple(
        column_levels
        if column_levels is not None
        else sorted({observation[column_attribute] for observation in rows})
    )

    row_index = {level: position for position, level in enumerate(resolved_rows)}
    column_index = {
        level: position for position, level in enumerate(resolved_columns)
    }

    counts = [[0] * len(resolved_columns) for _ in resolved_rows]
    for observation in rows:
        row_value = observation[row_attribute]
        column_value = observation[column_attribute]
        # Two separate lookups against two separate indexes. Keeping them
        # distinct is the point: a builder that reused `row_index` for the
        # column -- the classic copy-paste in a hand-rolled tally -- must not
        # be able to resolve, and this raises rather than folding the value
        # into some cell that happens to exist.
        if row_value not in row_index:
            raise UnknownAttributeLevel(
                f"{row_attribute}={row_value!r} is not in the declared levels "
                f"{resolved_rows!r}"
                if declared_rows
                else f"{row_attribute}={row_value!r} could not be indexed"
            )
        if column_value not in column_index:
            raise UnknownAttributeLevel(
                f"{column_attribute}={column_value!r} is not in the declared "
                f"levels {resolved_columns!r}"
                if declared_columns
                else f"{column_attribute}={column_value!r} could not be indexed"
            )
        counts[row_index[row_value]][column_index[column_value]] += 1

    return ContingencyTable(
        row_attribute=row_attribute,
        column_attribute=column_attribute,
        row_levels=resolved_rows,
        column_levels=resolved_columns,
        counts=tuple(tuple(row) for row in counts),
    )


def chi_squared(table: ContingencyTable) -> float:
    """
    Pearson's chi-squared for the table, under the independence model.

    Cells with a zero expected count contribute nothing -- they can only arise
    from an all-zero row or column, which carries no information about the
    association and would otherwise divide by zero.
    """
    n = table.n
    if n == 0:
        raise AssociationUnmeasurable(
            "empty_table",
            "no observations: chi-squared is undefined with n = 0, and "
            "returning 0.0 would claim independence nobody observed.",
        )
    row_totals = [sum(row) for row in table.counts]
    column_totals = [sum(column) for column in zip(*table.counts)]

    statistic = 0.0
    for row_position, row in enumerate(table.counts):
        for column_position, observed in enumerate(row):
            expected = (
                row_totals[row_position] * column_totals[column_position] / n
            )
            if expected:
                statistic += (observed - expected) ** 2 / expected
    return statistic


def cramers_v(table: ContingencyTable) -> float:
    """
    Cramer's V for the table. See the module docstring for the definition.

    REFUSES rather than returning a number when the table cannot express an
    association at all: n = 0, or fewer than two distinct rows or columns
    ACTUALLY USED. "Actually used" rather than "declared": a 3x3 table whose
    observations all landed in one row is a table with one row, and treating it
    as 3x3 would return a confident 0.0 for a calendar that used exactly one
    level of the attribute -- the strongest confound there is, reported as the
    weakest.
    """
    n = table.n
    if n == 0:
        raise AssociationUnmeasurable(
            "empty_table",
            "no observations: Cramer's V is undefined with n = 0.",
        )
    used_rows = sum(1 for row in table.counts if sum(row))
    used_columns = sum(1 for column in zip(*table.counts) if sum(column))
    if used_rows < 2 or used_columns < 2:
        raise AssociationUnmeasurable(
            "degenerate_table",
            f"{table.row_attribute} x {table.column_attribute} used "
            f"{used_rows} row(s) and {used_columns} column(s). With fewer than "
            f"two of either there is no association to measure -- and 0.0 "
            f"would read downstream as independence, which is the opposite of "
            f"what a single-level attribute means.",
        )

    denominator = n * (min(used_rows, used_columns) - 1)
    value = math.sqrt(chi_squared(table) / denominator)
    # Floating point can push a perfect association a hair past 1.0.
    return min(value, 1.0)


def _load_window(
    conn: Any, *, asset_id: int, start: dt.datetime, end: dt.datetime
) -> list[dict[str, str]]:
    """
    The window's attribute rows: [start, end) on `content_items.planned_for`.

    Half-open, so two adjacent quarters partition the calendar instead of
    double-counting the boundary week.
    """
    selected = ", ".join(f"ca.{column}" for column in CATEGORICAL_COLUMNS)
    rows = conn.execute(
        f"SELECT {selected} "
        "  FROM content_attributes ca "
        "  JOIN content_items ci ON ci.id = ca.content_item_id "
        " WHERE ci.asset_id = %s AND ci.planned_for >= %s AND ci.planned_for < %s "
        " ORDER BY ci.planned_for, ci.id",
        (asset_id, start, end),
    ).fetchall()
    return [dict(zip(CATEGORICAL_COLUMNS, row)) for row in rows]


def audit_calendar_correlation(
    conn: Any,
    *,
    asset_id: int,
    start: dt.datetime,
    end: dt.datetime,
    ceiling: float | None = None,
) -> CorrelationAudit:
    """
    Measure all 15 categorical pairs over [start, end) and judge each.

    `ceiling` omitted resolves the operator's invariant, which RAISES while it
    is null. There is no default, here or anywhere else: see the module
    docstring and the comment on the key.
    """
    if end <= start:
        raise ValueError(
            f"the audit window [{start.isoformat()}, {end.isoformat()}) is "
            f"empty or inverted."
        )
    resolved_ceiling = (
        float(ceiling) if ceiling is not None else get_pairwise_correlation_ceiling()
    )
    if ceiling is not None and (
        not math.isfinite(resolved_ceiling) or not (0.0 < resolved_ceiling <= 1.0)
    ):
        raise ValueError(
            f"ceiling {ceiling!r} is outside Cramer's V's range (0, 1]."
        )

    observations = _load_window(conn, asset_id=asset_id, start=start, end=end)

    results: list[PairCorrelation] = []
    for row_attribute, column_attribute in attribute_pairs():
        if not observations:
            results.append(
                PairCorrelation(
                    row_attribute=row_attribute,
                    column_attribute=column_attribute,
                    n=0,
                    unmeasurable="empty_table",
                )
            )
            continue
        table = contingency_table(
            observations,
            row_attribute=row_attribute,
            column_attribute=column_attribute,
        )
        try:
            value = cramers_v(table)
        except AssociationUnmeasurable as exc:
            results.append(
                PairCorrelation(
                    row_attribute=row_attribute,
                    column_attribute=column_attribute,
                    n=table.n,
                    unmeasurable=exc.reason,
                )
            )
            continue
        results.append(
            PairCorrelation(
                row_attribute=row_attribute,
                column_attribute=column_attribute,
                n=table.n,
                value=value,
            )
        )

    return CorrelationAudit(
        asset_id=asset_id,
        start=start,
        end=end,
        ceiling=resolved_ceiling,
        items=len(observations),
        pairs=tuple(results),
    )
