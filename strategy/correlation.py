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

ONE CHANNEL, and its OWN declared vocabulary (WR-06)
-------------------------------------------------------
The window is scoped to a single channel, and the channel's declared vocabulary
is a REQUIRED argument. Both halves close 05-REVIEW WR-06, which 05-VERIFICATION
found still open and called the reason criterion 5 is NOT MET rather than merely
blocked: with a ceiling set and a caller wired, the number this produced would
still not have been the number the criterion asks about.

*Why one channel.* The window used to filter on `content_items.asset_id` alone.
Every channel of an asset gets its OWN `ChannelVocabulary`, chosen by its own SMM
call, and its own `posts_per_week`, so each channel is a DIFFERENT experimental
design over a DIFFERENT level set. Pooling them makes `channel` a hidden
variable that determines several attributes at once.

MEASURED 2026-09-06 on this project's vocabulary, two channels at 10 posts/week
over one aligned 13-week cycle, the second channel's vocabulary disjoint from
the first's:

    per channel   all 15 pairs   0.015 - 0.033
    POOLED        all 15 pairs   0.448 - 0.578

Every pooled pair clears the 0.3 the research proposes; every per-channel pair
sits an order of magnitude below it. The pooled number is not measuring the
calendar -- it is measuring the fact that the asset has two channels.

It is NOT 1.0, and that is the uncomfortable part rather than a reassurance. A
first pass at this asserted 1.0 on the reasoning that disjoint vocabularies make
every table block-diagonal; the measurement refused it, because a row identifies
the BLOCK and not the cell inside it. So the pre-fix audit would not have failed
loudly. It would have reported a plausible 0.45-0.58 that reads exactly like a
real finding about hooks and formats. Recorded in
`tests/test_correlation_audit.py::test_pooling_two_channels_manufactures_the_confound_the_audit_hunts`,
which pins both sides.

`content_items` has no channel column -- an item reaches a channel through its
tactic's strategy (§B5) -- so the scope is an INNER join
`content_items -> tactics -> strategies`. That excludes items with a NULL
`tactic_id`, which is correct rather than incidental: an item no tactic claims
belongs to no channel's design, so it is not evidence about one. Production's
four hand-written Phase-3 items are exactly that shape.

*Why the levels are required.* `contingency_table` accepts declared levels and
refuses a value outside them; it was called with none, so the levels were
derived from whatever the window happened to contain and the out-of-vocabulary
refusal 05-02 built and mutation-hardened never ran on this path. An OPTIONAL
`levels=None` would have reproduced that exactly, so `vocabulary` has no
default. A row carrying a level the channel never declared is a defect -- the
calendar drawing outside its own design -- and it now raises rather than
silently becoming a new level, which is the failure a passing audit cannot be
distinguished from.

Declaring levels does NOT move the number for an honest calendar: `cramers_v`
counts rows and columns ACTUALLY USED, so a declared-but-unused level cannot
inflate `min(r, c)` or rescue a degenerate table. Measured 2026-09-06 rather
than reasoned: an aligned quarter of this design at 4/7/10/14/21 posts per week
gives worst pairs 0.0720 / 0.0673 / 0.0325 / 0.0264 / 0.0274, and all 15 pairs
agree with the derived-level figures to within 1e-12 at every slot count. So
this change makes an out-of-vocabulary row REFUSE without altering what a
compliant calendar measures. Pinned by
`test_declaring_the_levels_does_not_move_an_honest_calendars_number`.

The vocabulary is accepted as a plain mapping (or anything with a `.columns()`
accessor, which is what `agents.hypotheses.ChannelVocabulary` provides). This
module deliberately imports nothing from `agents/`: it is a statistics module
that a guard on the publish path now depends on, and pulling a Pydantic model
graph in behind it would put a model schema in the import path of a refusal.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import itertools
import math
from typing import Any, Iterable, Mapping, Sequence

from config.story_types import NON_LEVELS, STORY_TYPES
from config.settings import (
    CorrelationCeilingNotConfigured,
    get_pairwise_correlation_ceiling,
)

__all__ = [
    "CATEGORICAL_COLUMNS",
    "NESTED_COLUMNS",
    "NOT_APPLICABLE",
    "AttributeValueMissing",
    "AssociationUnmeasurable",
    "ContingencyTable",
    "CorrelationAudit",
    "CorrelationCeilingNotConfigured",
    "PairCorrelation",
    "UnknownAttributeLevel",
    "VocabularyNotDeclared",
    "attribute_pairs",
    "audit_calendar_correlation",
    "contingency_table",
    "cramers_v",
    "declared_levels",
]

#: The seven CATEGORICAL `content_attributes` columns, in schema order.
#:
#: `uses_trend_audio` and `template_id` are excluded on the same grounds
#: `ChannelVocabulary` excludes them: the first is a boolean with no vocabulary
#: and the second is an identifier, not a category. Seven choose two is 21
#: pairs. `story_type` joined on 2026-10-28 (migration 038); see
#: `NESTED_COLUMNS` for why its pairs are measured on video rows only.
CATEGORICAL_COLUMNS: tuple[str, ...] = (
    "hook_type",
    "format",
    "topic_cluster",
    "cta_type",
    "length_bucket",
    "time_block",
    "story_type",
)

#: Columns defined only on part of the calendar, each mapped to the values that
#: mean "not applicable here". `story_type` exists only for video: every still
#: is `none`, so over ALL rows `format x story_type` is a functional
#: relationship by construction and would breach any ceiling while saying
#: nothing about the design. A pair that involves a nested column is therefore
#: measured on the rows where that column holds a real level, and carries its
#: own `n` to say so.
NESTED_COLUMNS: dict[str, frozenset[str]] = {"story_type": NON_LEVELS}

#: Declared levels for a nested column a vocabulary does not name.
#: `ChannelVocabulary` always carries `story_type` (it defaults), so this
#: serves plain-mapping vocabularies written before 038, which would otherwise
#: fail as undeclared.
_NESTED_DEFAULT_LEVELS: dict[str, tuple[str, ...]] = {"story_type": STORY_TYPES}

#: The `unmeasurable` reason for a nested pair in a window that has rows but
#: none where the nested column applies -- an image-only channel, or one whose
#: every reel was built by a lane that records no story type. Not a pair nobody
#: CHECKED but a pair that does not exist for this calendar, so it does not
#: fail `passed`. A window with no rows at all is still `empty_table`.
NOT_APPLICABLE = "not_applicable"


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


class VocabularyNotDeclared(ValueError):
    """
    The audit was handed no usable declared vocabulary for the channel.

    A `ValueError` and not a soft fallback to observed levels. Falling back is
    WR-06 itself: it is what `contingency_table`'s `row_levels=None` path does,
    and it turns "the calendar drew outside its design" into "the design has one
    more level than we thought" without anybody being told. The vocabulary is a
    thing the channel strategy DECIDED, so a caller that cannot produce it is a
    caller that does not know what it is auditing.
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
    #: WHICH channel's design this measured. Not optional and not derived: an
    #: audit that did not say which channel it read is an audit whose number
    #: cannot be compared with next quarter's (WR-06).
    channel_id: int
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
        A pass is a positive claim that every pair was checked and cleared.

        So an unmeasurable pair fails it. That is not the same failure as a
        confound -- `offenders` and `unmeasurable` say which -- but it is not a
        pass either, because a pair nobody could measure is a pair nobody
        checked, and REQ-021's claim is about all of them. The one exception is
        `NOT_APPLICABLE`: a nested pair with nothing to apply to is absent from
        this calendar's design, not unchecked within it.
        """
        return not self.offenders and all(
            p.unmeasurable == NOT_APPLICABLE for p in self.unmeasurable
        )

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
    """The 21 unordered column pairs, in a stable order."""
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


def declared_levels(vocabulary: Any) -> dict[str, tuple[str, ...]]:
    """
    The channel's declared vocabulary as `{column: levels}`, validated.

    Accepts a plain mapping or anything exposing `.columns()` --
    `agents.hypotheses.ChannelVocabulary` does, and duck-typing it is how this
    module stays free of an `agents/` import (see the module docstring: a guard
    on the publish path imports this one).

    Validated rather than trusted, because the levels are about to become the
    thing an out-of-vocabulary value is refused AGAINST. A vocabulary missing a
    column would make that column's pairs unauditable; one carrying an extra
    column would declare levels for something no pair reads; a duplicated level
    would give a contingency table two columns for one value and halve its
    counts. All three are refused rather than tidied.
    """
    raw = vocabulary.columns() if hasattr(vocabulary, "columns") else vocabulary
    if not isinstance(raw, Mapping):
        raise VocabularyNotDeclared(
            f"the declared vocabulary must be a mapping of the categorical "
            f"columns {list(CATEGORICAL_COLUMNS)} to their levels, or an object "
            f"with a .columns() accessor; got {type(vocabulary).__name__}"
        )

    raw = {**_NESTED_DEFAULT_LEVELS, **raw}
    missing = [column for column in CATEGORICAL_COLUMNS if column not in raw]
    extra = sorted(set(raw) - set(CATEGORICAL_COLUMNS))
    if missing or extra:
        raise VocabularyNotDeclared(
            f"the declared vocabulary must name exactly "
            f"{list(CATEGORICAL_COLUMNS)}; missing {missing}, unexpected "
            f"{extra}. A column with no declared levels cannot be audited, and "
            f"one nothing reads is a level list somebody will trust."
        )

    resolved: dict[str, tuple[str, ...]] = {}
    for column in CATEGORICAL_COLUMNS:
        levels = tuple(str(level) for level in raw[column])
        if not levels:
            raise VocabularyNotDeclared(
                f"{column!r} declares no levels; there is nothing for an "
                f"observation to be inside or outside of."
            )
        if len(set(levels)) != len(levels):
            raise VocabularyNotDeclared(
                f"{column!r} declares a level twice ({levels!r}); a repeated "
                f"level gives the contingency table two cells for one value "
                f"and splits its count between them."
            )
        resolved[column] = levels
    return resolved


def _load_window(
    conn: Any,
    *,
    asset_id: int,
    channel_id: int,
    start: dt.datetime,
    end: dt.datetime,
) -> list[dict[str, str]]:
    """
    ONE channel's attribute rows in [start, end) on `content_items.planned_for`.

    Half-open, so two adjacent quarters partition the calendar instead of
    double-counting the boundary week.

    Scoped to the channel, not merely to the asset (WR-06). `content_items` has
    no channel column -- §B5 gives an item an asset and lets it reach a channel
    through its tactic's strategy -- so the scope is an INNER join out to
    `strategies.channel_id`. Two consequences, both intended:

      * an item whose `tactic_id` is NULL is EXCLUDED. It belongs to no
        channel's design, so it is not evidence about one. Production's four
        hand-written Phase-3 items are exactly that shape.
      * `asset_id` is kept in the predicate even though the channel already
        implies it. It is redundant only while `channels.asset_id` and
        `strategies.asset_id` agree; keeping it means a caller cannot read one
        asset's calendar by passing another asset's channel id.
    """
    selected = ", ".join(f"ca.{column}" for column in CATEGORICAL_COLUMNS)
    rows = conn.execute(
        f"SELECT {selected} "
        "  FROM content_attributes ca "
        "  JOIN content_items ci ON ci.id = ca.content_item_id "
        "  JOIN tactics t        ON t.id = ci.tactic_id "
        "  JOIN strategies s     ON s.id = t.strategy_id "
        " WHERE ci.asset_id = %s AND s.channel_id = %s "
        "   AND ci.planned_for >= %s AND ci.planned_for < %s "
        " ORDER BY ci.planned_for, ci.id",
        (asset_id, channel_id, start, end),
    ).fetchall()
    return [dict(zip(CATEGORICAL_COLUMNS, row)) for row in rows]


def _rows_for_pair(
    observations: Sequence[Mapping[str, Any]], row_attribute: str, column_attribute: str
) -> list[Mapping[str, Any]]:
    """The observations a pair is measured on: all, minus non-level nested rows."""
    excluded = [
        (column, NESTED_COLUMNS[column])
        for column in (row_attribute, column_attribute)
        if column in NESTED_COLUMNS
    ]
    if not excluded:
        return list(observations)
    return [
        row
        for row in observations
        if not any(row.get(column) in values for column, values in excluded)
    ]


def audit_calendar_correlation(
    conn: Any,
    *,
    asset_id: int,
    channel_id: int,
    vocabulary: Any,
    start: dt.datetime,
    end: dt.datetime,
    ceiling: float | None = None,
) -> CorrelationAudit:
    """
    Measure all 21 categorical pairs over ONE channel's [start, end) and judge each.

    A pair involving a NESTED column (`story_type`) is measured on the rows
    where that column holds a real level only; see `NESTED_COLUMNS`.

    `ceiling` omitted resolves the operator's invariant, which RAISES while it
    is null. There is no default, here or anywhere else: see the module
    docstring and the comment on the key.

    `channel_id` and `vocabulary` are REQUIRED and neither has a default. They
    are WR-06's two halves, and a default on either would restore the defect it
    was added to remove -- a `None` channel meaning "all of them" is the pooled
    window, and a `None` vocabulary meaning "whatever turned up" is the derived
    level set. See the module docstring for what each one does to the number.

    Raises
    ------
    CorrelationCeilingNotConfigured -- no ceiling supplied and none configured.
    VocabularyNotDeclared -- the declared vocabulary is unusable.
    UnknownAttributeLevel -- a row in the window carries a level this channel
        never declared. Propagates rather than being reported per pair: it is a
        defect in the CALENDAR, not an inability to measure this one pair, and
        an audit that reported it as an unmeasurable pair would keep answering
        for the other fourteen as though the calendar were sound.
    AttributeValueMissing -- a row in the window has NULL in a categorical
        column. Since migration 011 the schema refuses that shape, so reaching
        this means the schema was relaxed.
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

    levels = declared_levels(vocabulary)
    observations = _load_window(
        conn, asset_id=asset_id, channel_id=channel_id, start=start, end=end
    )

    results: list[PairCorrelation] = []
    for row_attribute, column_attribute in attribute_pairs():
        pair_rows = _rows_for_pair(observations, row_attribute, column_attribute)
        if not pair_rows:
            results.append(
                PairCorrelation(
                    row_attribute=row_attribute,
                    column_attribute=column_attribute,
                    n=0,
                    unmeasurable=NOT_APPLICABLE if observations else "empty_table",
                )
            )
            continue
        table = contingency_table(
            pair_rows,
            row_attribute=row_attribute,
            column_attribute=column_attribute,
            # DECLARED, not derived. This is the half of WR-06 that makes the
            # out-of-vocabulary refusal reachable from production.
            row_levels=levels[row_attribute],
            column_levels=levels[column_attribute],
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
        channel_id=channel_id,
        start=start,
        end=end,
        ceiling=resolved_ceiling,
        items=len(observations),
        pairs=tuple(results),
    )
