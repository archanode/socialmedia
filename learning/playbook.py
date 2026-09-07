"""
The ONLY module that writes `playbook`, and the ONLY one that READS its
statistical columns.

REQ-006 in one sentence: "no code path may read a playbook entry as a boolean."

Why that needs an ENFORCED READER and not just an enforced writer
------------------------------------------------------------------
`learning/scorecards.py` established this project's single-writer discipline for
REQ-007 and stated -- correctly, for that requirement -- that "reading either
table is legal everywhere... a rule that forbade reading is a rule that gets
routed around." Do not carry that sentence over here. REQ-007 restricts WHO
WRITES; open reads cost it nothing. REQ-006 restricts HOW A BELIEF MAY BE READ,
and the typed object below prevents a boolean read only for callers who go
through it.

The concrete unguarded path, which is not hypothetical -- it is what a
reasonable person builds next: an agent-context builder runs its own
`SELECT posterior_prob, status FROM playbook`, gets a bare float, and writes
`if row.posterior_prob:`. A posterior of exactly 0.0 -- a real, valid, strongly
held belief that the attribute does NOT work -- is falsy in Python and reads as
"no belief at all". The belief inverts silently, and every test of the accessor
stays green because the accessor was not involved.

So `tests/test_playbook_writer.py` scans statistical READS as well as writes
(its Rule R), and its docstring carries the full argument, because the next
reader's instinct will be to simplify Rule R back to the weaker precedent.
06-RESEARCH asked for exactly this from the start: "one enforced writer, ONE
ENFORCED READER, both scanned."

What is deliberately still legal from anywhere: `SELECT count(*) FROM playbook`
and `SELECT id FROM playbook`. Existence and cardinality cannot misread a
belief, and 06-04's rollback proof counts this table.

Why the entry has no truthiness
---------------------------------
`PlaybookEntry` defines neither `__bool__` nor `__len__`. Python's default makes
every instance truthy, so `if entry:` is uninformative rather than wrong -- and
that is the point. Nothing on this object LOOKS like a yes/no answer by
accident; a caller has to name the field or the property it wants, and
`is_a_rule_in_force` is the only thing here that answers a yes/no question at
all. It refuses today, because the bar it consults is null.

Every proof of this module runs against CONSTRUCTED rows. Production holds zero
`playbook` rows (verified 2026-09-06), so nothing here has ever rendered a
belief anyone measured.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
from typing import Any

import psycopg

from config.settings import get_playbook_rule_threshold

__all__ = [
    "EVIDENCE_SOURCES",
    "EVIDENCE_SOURCE_BLENDED",
    "EVIDENCE_SOURCE_COMPETITOR_PRIOR",
    "EVIDENCE_SOURCE_OWN",
    "PLAYBOOK_STATUSES",
    "PlaybookEntry",
    "read_playbook_entries",
    "render_for_agent_context",
    "write_playbook_entry",
]


#: `playbook.evidence_source`, migration 014's closed vocabulary.
#:
#: Restated nowhere else in production code, and asserted against both the
#: migration file's text and the live CHECK -- `apply_pending` never re-runs an
#: applied file, so a database assertion alone proves nothing about the file
#: that is still on disk.
EVIDENCE_SOURCE_OWN = "own"
EVIDENCE_SOURCE_COMPETITOR_PRIOR = "competitor_prior"
EVIDENCE_SOURCE_BLENDED = "blended"
EVIDENCE_SOURCES: tuple[str, ...] = (
    EVIDENCE_SOURCE_OWN,
    EVIDENCE_SOURCE_COMPETITOR_PRIOR,
    EVIDENCE_SOURCE_BLENDED,
)

#: `playbook.status`, migration 002's closed vocabulary.
PLAYBOOK_STATUSES: tuple[str, ...] = ("hypothesis", "validated", "deprecated")


@dataclasses.dataclass(frozen=True)
class PlaybookEntry:
    """
    One stored belief: the number, its uncertainty, its evidence and its label.

    Frozen, with non-optional floats for `posterior_prob`, `ci_low` and
    `ci_high`. Those annotations are honest only because migration 014 made the
    columns NOT NULL -- a non-optional field over a nullable column is a crash
    deferred to the first NULL row, which is why the schema change came first in
    this plan rather than after the type.

    NO `__bool__`, NO `__len__`. See the module docstring.
    """

    id: int
    asset_id: int | None
    scope: str
    hypothesis: str
    posterior_prob: float
    ci_low: float
    ci_high: float
    #: OWN matured observations. A competitor-seeded belief has zero here no
    #: matter how confident `posterior_prob` looks -- see `learning.posteriors`.
    n_obs: int
    evidence_source: str
    status: str
    first_validated_at: dt.datetime | None = None
    last_reaffirmed_at: dt.datetime | None = None

    @property
    def is_a_rule_in_force(self) -> bool:
        """
        Is this belief strong enough to act on? NOT "is there enough evidence".

        Two conditions, both necessary: the entry is `validated`, and its
        posterior is at or above `playbook_rule_threshold`.

        RAISES `PlaybookRuleThresholdNotSet` today, because that key is null.
        That is the answer, not a failure: a belief cannot be "in force" under a
        bar nobody has set, and the direction a default would fail in is a
        hypothesis behaving like a rule.

        What this property deliberately does NOT check is `n_obs`. REQ-005's
        evidence threshold is a separate question with a separate number, and a
        caller doing strategy promotion must check it itself -- reading
        `posterior_prob` without `n_obs` is 06-RESEARCH's named laundering trap,
        and folding both into one boolean here would hide which half failed.
        This property answers "is the belief strong". It never answers "is there
        enough of our own evidence to act on it".
        """
        return (
            self.status == "validated"
            and self.posterior_prob >= get_playbook_rule_threshold()
        )

    @property
    def ci_width(self) -> float:
        return self.ci_high - self.ci_low


def _row_to_entry(row: Any) -> PlaybookEntry:
    return PlaybookEntry(
        id=int(row[0]),
        asset_id=None if row[1] is None else int(row[1]),
        scope=str(row[2]),
        hypothesis=str(row[3]),
        posterior_prob=float(row[4]),
        ci_low=float(row[5]),
        ci_high=float(row[6]),
        n_obs=int(row[7]),
        evidence_source=str(row[8]),
        status=str(row[9]),
        first_validated_at=row[10],
        last_reaffirmed_at=row[11],
    )




def write_playbook_entry(
    conn: psycopg.Connection,
    *,
    scope: str,
    hypothesis: str,
    posterior_prob: float,
    ci_low: float,
    ci_high: float,
    n_obs: int,
    evidence_source: str,
    status: str,
    asset_id: int | None = None,
    first_validated_at: dt.datetime | None = None,
    last_reaffirmed_at: dt.datetime | None = None,
) -> PlaybookEntry:
    """
    Write one belief. The only path by which a `playbook` row comes into being.

    Every statistical field is REQUIRED -- no defaults, no `| None`. The
    database now refuses a row missing any of them (migration 014), and this
    signature refuses it one tier earlier, where the caller can still be told
    which one it forgot. Two tiers, deliberately, for migration 011's reason:
    the schema is one migration away from being relaxed by anybody.
    """
    if evidence_source not in EVIDENCE_SOURCES:
        raise ValueError(
            f"evidence_source {evidence_source!r} is not one of "
            f"{list(EVIDENCE_SOURCES)} (migration 014's CHECK). Provenance is "
            f"not a free-text field: an unrecognised source is a belief nobody "
            f"can trace back to whose posts it came from."
        )
    if status not in PLAYBOOK_STATUSES:
        raise ValueError(
            f"status {status!r} is not one of {list(PLAYBOOK_STATUSES)} "
            f"(migration 002's CHECK)."
        )
    for name, number in (
        ("posterior_prob", posterior_prob),
        ("ci_low", ci_low),
        ("ci_high", ci_high),
    ):
        if not (0.0 <= float(number) <= 1.0):
            raise ValueError(
                f"{name} is {number!r}; a posterior probability and its "
                f"credible bounds are all in [0, 1]."
            )
    if ci_low > ci_high:
        raise ValueError(
            f"ci_low ({ci_low}) is above ci_high ({ci_high}); that is not an "
            f"interval."
        )
    if n_obs < 0:
        raise ValueError(
            f"n_obs is {n_obs!r}. It counts our own matured observations, and "
            f"a negative count would un-observe something that happened."
        )

    row = conn.execute(
        "INSERT INTO playbook "
        "(asset_id, scope, hypothesis, posterior_prob, ci_low, ci_high, n_obs, "
        "evidence_source, status, first_validated_at, last_reaffirmed_at) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "RETURNING id, asset_id, scope, hypothesis, posterior_prob, ci_low, "
        "ci_high, n_obs, evidence_source, status, first_validated_at, "
        "last_reaffirmed_at",
        (
            asset_id,
            scope,
            hypothesis,
            float(posterior_prob),
            float(ci_low),
            float(ci_high),
            int(n_obs),
            evidence_source,
            status,
            first_validated_at,
            last_reaffirmed_at,
        ),
    ).fetchone()
    return _row_to_entry(row)


def read_playbook_entries(
    conn: psycopg.Connection,
    *,
    scope: str | None = None,
    asset_id: int | None = None,
    status: str | None = None,
) -> tuple[PlaybookEntry, ...]:
    """
    Every matching belief, as typed entries. Never dicts, never bare floats.

    Returns a tuple rather than a list for the same reason `PlaybookEntry` is
    frozen: a caller that can mutate the result can build a "simplified" view of
    it, and the simplification that gets built is always the one that drops the
    fields REQ-006 requires to travel together.
    """
    # ONE plain string literal, with NULL-tolerant predicates rather than a
    # WHERE clause assembled from fragments. Composed SQL beside a governed
    # table is a Rule D violation in `tests/test_playbook_writer.py`, and the
    # rule is right even though this module is excluded from it: SQL a scanner
    # cannot read has to land in the same branch as SQL that violates. Writing
    # the filters as `%s IS NULL OR column = %s` keeps the statement literal and
    # keeps every value parameterised.
    rows = conn.execute(
        "SELECT id, asset_id, scope, hypothesis, posterior_prob, ci_low, "
        "ci_high, n_obs, evidence_source, status, first_validated_at, "
        "last_reaffirmed_at "
        "FROM playbook "
        " WHERE (%s::text IS NULL OR scope = %s) "
        "   AND (%s::bigint IS NULL OR asset_id = %s) "
        "   AND (%s::text IS NULL OR status = %s) "
        " ORDER BY id",
        (scope, scope, asset_id, asset_id, status, status),
    ).fetchall()
    return tuple(_row_to_entry(row) for row in rows)


def render_for_agent_context(entries: tuple[PlaybookEntry, ...] | list[Any]) -> str:
    """
    Render beliefs for an agent prompt, with the label attached to the number.

    Every line carries the posterior, the credible interval, `n_obs`, the
    evidence source AND the status word together, and they travel together
    because a model reading "0.62" with nothing beside it will treat it as a
    fact for exactly the reason a human would.

    A `hypothesis` entry is rendered as HYPOTHESIS UNDER TEST, in those words.
    Not "likely", not "probably" -- 06-RESEARCH's Pitfall 1 is a confident-
    looking number reaching a reader who has no way to tell how thin it is, and
    hedging adverbs are what that failure sounds like on its way past review.

    A competitor-seeded entry says so on its own line. `n_obs=0` next to a
    confident posterior is the visible contradiction that makes the provenance
    legible without the reader having to know the rule.
    """
    if not entries:
        return "(no playbook entries)"

    lines: list[str] = []
    for entry in entries:
        label = (
            "HYPOTHESIS UNDER TEST"
            if entry.status == "hypothesis"
            else entry.status.upper()
        )
        provenance = (
            "own evidence"
            if entry.evidence_source == EVIDENCE_SOURCE_OWN
            else f"evidence source: {entry.evidence_source}"
        )
        lines.append(
            f"[{label}] {entry.hypothesis} "
            f"(posterior {entry.posterior_prob:.2f}, "
            f"{int(round(100 * (entry.ci_high - entry.ci_low)))}%-wide CI "
            f"[{entry.ci_low:.2f}, {entry.ci_high:.2f}], "
            f"n_obs={entry.n_obs}, {provenance})"
        )
    return "\n".join(lines)
