"""
REQ-007's scorecards, computed. Input KPIs only, by arithmetic, for everyone but
the grader.

`learning/scorecards.py` shipped in Phase 5 as a chokepoint with no production
caller: `write_scorecard` refuses a non-Growth grader, refuses an unregistered
role and refuses Growth's OWN row, and until now nothing in this repository has
ever written a scorecard outside a test. This module is the caller that access
control was built ahead of, and the order matters -- a chokepoint added after
the code that would have needed to route through it is one path among several.

WHAT A SCORECARD IS ALLOWED TO CONTAIN
----------------------------------------
Measured external KPIs, and nothing else. REQ-007: "Agents never grade
themselves. Growth & Analytics scores every post and every agent.
Self-assessment never triggers a change; measured external KPIs do." So every
number in `kpi_json` is a rollup of `post_scores` rows -- percentile ranks,
composite scores, breakouts -- and there is no field anywhere for an agent's
opinion of its own work, no confidence, no self-report, no reflection text.
`tests/test_learning_cycle.py` asserts the key set against a closed vocabulary
so a field cannot arrive later by being plausible.

NOTHING HERE CALLS A MODEL. The verdict this module writes is `None`: a verdict
is a judgement, judgements about agents are Growth's, and Growth is a role in
`agents/roster.py` with a charter -- not a function in this file. Writing a
verdict string here would be this module grading, which is one substitution away
from the thing REQ-007 forbids.

HOW A POST IS ATTRIBUTED TO AN AGENT
--------------------------------------
Through the rows, never through a name in a prompt:

    post_scores -> publications -> content_items -> tactics.owner_agent
                                                 -> strategies.created_by_agent

A content item is planned against a TACTIC, the tactic has an owner, and the
tactic hangs off a STRATEGY whose author is on the row. So a specialist is
credited with the posts that came out of the tactics they wrote, and a
strategist with the posts that came out of the strategies they authored. An item
with no `tactic_id` is attributable to nobody and is counted as such -- named in
the result rather than dropped, because an unattributed post is a fact about the
calendar and a silently dropped one is a fact about this function.

THE GROWTH ROW: ITS ABSENCE IS RECORDED, AND NOTHING ROUTES AROUND IT
----------------------------------------------------------------------
`write_scorecard` raises `SelfAssessmentRefused` when the ROW's `agent_role` is
Growth, and the refusal keys on the row rather than on the caller because when
Growth grades Growth the caller IS the legitimate one. This module could
therefore trip that refusal by accident -- Growth is a registered role, it
appears in `agents/roster.py`, and a rollup that iterated every role would
reach it.

THE DECISION, MADE HERE VISIBLY: Growth is EXCLUDED FROM THE ROLLUP AND ITS
ABSENCE IS RETURNED. `AgentKPIRollup.unassessable` names the role and states
why, so every caller of this function receives the gap alongside the results
instead of receiving a list that quietly has one fewer row than the roster.

What was NOT done, and why each was rejected:

  * writing Growth's row through a second path -- that is the self-assessment
    REQ-007 forbids wearing an override's face, which `write_scorecard`'s own
    refusal message says in as many words;
  * filtering Growth out silently -- the refusal exists to be visible, and a
    silent skip produces a scorecard set that looks complete;
  * catching `SelfAssessmentRefused` and continuing -- an `except` around a
    control is the shape that turns a control into a warning.

Growth's own oversight, if this system is to have one, has to come from a
mechanism that is not Growth. Nothing in this repository provides one. That is
an open item, not a solved one, and it is recorded in the plan's SUMMARY as
such.

AN EMPTY WINDOW REFUSES RATHER THAN WRITING ZEROS
---------------------------------------------------
`EmptyObservationWindow` (threat T-06-23). A scorecard reading "median composite
0.0, 0 posts" is indistinguishable, a month later, from a measured verdict that
an agent produced nothing worth reading -- and the difference between "we did
not measure" and "we measured nothing" is the entire value of the row.

CONSTRUCTED DATA
------------------
Nothing here has ever run against a measured KPI. Production holds zero
`post_scores` rows (re-verified 2026-09-07), so this module has never written a
scorecard about a real agent's real work and no figure it can produce today is
evidence about an agent.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import statistics
from typing import Any

import psycopg

from agents.roster import AGENT_ROLES, GROWTH_AGENT_ROLE
from db.client import log_event
from learning.scorecards import write_scorecard

__all__ = [
    "AgentKPIRollup",
    "AgentPeriodKPIs",
    "EmptyObservationWindow",
    "KPI_FIELDS",
    "UNASSESSABLE_ROLES",
    "write_agent_scorecards_for_period",
]

#: The closed vocabulary of `kpi_json` keys. Every one is a rollup of measured
#: externals; there is no self-assessment field and a test asserts this set is
#: exactly what gets written, so a "confidence" or "self_rating" key cannot
#: arrive later by looking harmless next to the others.
KPI_FIELDS = (
    "posts_scored",
    "median_percentile_rank",
    "median_composite_score",
    "breakouts",
    "breakout_rate",
    "negative_signal_flagged",
    "negative_signal_unmeasurable",
)

#: Roles this path structurally cannot grade, and why. One entry today.
#:
#: A mapping rather than a set, because the REASON is the useful half: a caller
#: that receives "growth_analytics: ..." can tell an operator what is missing
#: and what would have to change, where a bare exclusion list reads as
#: configuration somebody could edit.
UNASSESSABLE_ROLES: dict[str, str] = {
    GROWTH_AGENT_ROLE: (
        "REQ-007: agents never grade themselves. learning.scorecards."
        "write_scorecard raises SelfAssessmentRefused on this ROW, whoever "
        "calls it, so this path cannot produce a scorecard for the role that "
        "produces every other one. Growth's oversight has to come from a "
        "mechanism that is not Growth; this system does not have one, and "
        "adding a bypass here would be the self-assessment the requirement "
        "forbids wearing an override's face."
    )
}


class EmptyObservationWindow(ValueError):
    """
    The period holds no scored publications at all, so nothing was measured.

    Refused rather than written as zeros (threat T-06-23). A row saying an agent
    scored 0 posts at a median composite of 0.0 is a MEASUREMENT to everyone who
    reads it afterwards, and the pipeline that wrote it had measured nothing.
    """

    reason = "empty_observation_window"


@dataclasses.dataclass(frozen=True)
class AgentPeriodKPIs:
    """One agent's measured inputs for one period, before it becomes a row."""

    agent_role: str
    posts_scored: int
    median_percentile_rank: float
    median_composite_score: float
    breakouts: int
    breakout_rate: float
    negative_signal_flagged: int
    negative_signal_unmeasurable: int

    def as_kpi_json(self) -> dict[str, Any]:
        """
        The `kpi_json` payload. EXACTLY `KPI_FIELDS`, built from the field names.

        Built by iterating the vocabulary rather than by writing a dict literal:
        a literal and the vocabulary would be two records of the same fact, and
        the one that drifts is always the one nobody re-reads.
        """
        return {field: getattr(self, field) for field in KPI_FIELDS}


@dataclasses.dataclass(frozen=True)
class AgentKPIRollup:
    """
    What one period's rollup produced, INCLUDING what it could not produce.

    `unassessable` and `unattributed_publications` are required parts of the
    result rather than log lines, for `ScoringPass.deferred`'s reason: a gap
    that only exists in a log is a gap nobody reconciles.
    """

    period: str
    asset_id: int | None
    scorecards: tuple[tuple[str, int], ...]
    kpis: tuple[AgentPeriodKPIs, ...]
    #: role -> why this path cannot grade it. Always non-empty (Growth).
    unassessable: dict[str, str]
    #: Scored publications that trace to no agent at all.
    unattributed_publications: tuple[int, ...]
    publications_considered: int


def _median(values: list[float]) -> float:
    return float(statistics.median(values)) if values else 0.0


def _attributed_rows(
    conn: psycopg.Connection,
    *,
    asset_id: int | None,
    since: dt.datetime,
    until: dt.datetime,
) -> list[tuple[int, str | None, str | None, float, float, bool, bool, bool]]:
    """
    Every scored publication in the window with the two agents it traces to.

    LEFT JOINs the whole way down, so a publication with no tactic and a tactic
    with no strategy still come back with NULLs rather than disappearing. A join
    that silently drops the unattributable rows would make
    `unattributed_publications` structurally always empty, which is the same
    defect as not counting them.
    """
    return conn.execute(
        "SELECT s.publication_id, t.owner_agent, st.created_by_agent, "
        "       s.percentile_rank, s.composite_score, s.breakout, "
        "       s.negative_signal_flag, s.negative_signal_unmeasurable "
        "  FROM post_scores s "
        "  JOIN publications p ON p.id = s.publication_id "
        "  JOIN channels c ON c.id = p.channel_id "
        "  JOIN content_items i ON i.id = p.content_item_id "
        "  LEFT JOIN tactics t ON t.id = i.tactic_id "
        "  LEFT JOIN strategies st ON st.id = t.strategy_id "
        " WHERE s.matured_at IS NOT NULL "
        "   AND s.matured_at >= %s AND s.matured_at < %s "
        "   AND s.percentile_rank IS NOT NULL "
        "   AND s.composite_score IS NOT NULL "
        "   AND (%s::bigint IS NULL OR c.asset_id = %s::bigint) "
        " ORDER BY s.publication_id",
        (since, until, asset_id, asset_id),
    ).fetchall()


def write_agent_scorecards_for_period(
    conn: psycopg.Connection,
    *,
    period: str,
    since: dt.datetime,
    until: dt.datetime,
    asset_id: int | None = None,
    scored_by: str = GROWTH_AGENT_ROLE,
) -> AgentKPIRollup:
    """
    Roll up measured post KPIs per agent for one period and write the rows.

    `since`/`until` are supplied rather than derived from `period`, and the
    asymmetry is deliberate: `period` is a LABEL the row carries and the window
    is a FACT the query needs, and deriving one from the other would make
    "2026-08" mean a specific pair of timestamps by convention -- the D-45 shape
    that has already cost this project once. The caller states both and they are
    recorded together.

    Half-open `[since, until)`, so consecutive periods partition the timeline
    and no publication is counted in two scorecards.

    Writes THROUGH `learning.scorecards.write_scorecard`, which is the single
    writer REQ-007 requires and the AST scan in
    `tests/test_scorecard_writer.py` enforces. Nothing here composes an INSERT.

    Raises `EmptyObservationWindow` when the window holds no scored publication
    at all. See the module docstring.
    """
    rows = _attributed_rows(conn, asset_id=asset_id, since=since, until=until)
    if not rows:
        raise EmptyObservationWindow(
            f"no scored publications matured in [{since.isoformat()}, "
            f"{until.isoformat()}) for asset_id={asset_id!r}, so there is "
            f"nothing to roll up. Refusing rather than writing a scorecard of "
            f"zeros for every agent: a row saying an agent scored 0 posts at a "
            f"median composite of 0.0 reads as a MEASUREMENT afterwards, and "
            f"nothing was measured. (post_scores has held real rows since "
            f"2026-09-16; an empty window here means none matured in THIS range "
            f"for this asset.)"
        )

    buckets: dict[str, list[tuple[float, float, bool, bool, bool]]] = {}
    unattributed: list[int] = []
    for (
        publication_id,
        owner_agent,
        created_by_agent,
        percentile_rank,
        composite_score,
        breakout,
        flagged,
        unmeasurable,
    ) in rows:
        observation = (
            float(percentile_rank),
            float(composite_score),
            bool(breakout),
            bool(flagged),
            bool(unmeasurable),
        )
        credited = False
        for role in (owner_agent, created_by_agent):
            if role is None or role not in AGENT_ROLES:
                # A role string outside the closed vocabulary is NOT silently
                # normalised. `write_scorecard` would refuse it anyway
                # (`UnregisteredAgentRole`); skipping it here keeps the refusal
                # about the WRITE rather than turning a data problem into an
                # exception in the middle of a rollup.
                continue
            if role in UNASSESSABLE_ROLES:
                continue
            buckets.setdefault(role, []).append(observation)
            credited = True
        if not credited:
            unattributed.append(int(publication_id))

    kpis: list[AgentPeriodKPIs] = []
    written: list[tuple[str, int]] = []
    for role in sorted(buckets):
        observations = buckets[role]
        breakouts = sum(1 for o in observations if o[2])
        rollup = AgentPeriodKPIs(
            agent_role=role,
            posts_scored=len(observations),
            median_percentile_rank=_median([o[0] for o in observations]),
            median_composite_score=_median([o[1] for o in observations]),
            breakouts=breakouts,
            breakout_rate=breakouts / len(observations),
            negative_signal_flagged=sum(1 for o in observations if o[3]),
            negative_signal_unmeasurable=sum(1 for o in observations if o[4]),
        )
        kpis.append(rollup)
        scorecard_id = write_scorecard(
            conn,
            scored_by=scored_by,
            agent_role=role,
            asset_id=asset_id,
            period=period,
            kpi_json=rollup.as_kpi_json(),
            # NO VERDICT. A verdict is a judgement and this module computes
            # rollups. See the module docstring.
            verdict=None,
        )
        written.append((role, int(scorecard_id)))

    log_event(
        conn,
        "learning.agent_scorecards_written",
        period=period,
        asset_id=asset_id,
        window_start=since.isoformat(),
        window_end=until.isoformat(),
        roles=[role for role, _ in written],
        unassessable=sorted(UNASSESSABLE_ROLES),
        unattributed_publications=unattributed,
        publications_considered=len(rows),
    )

    return AgentKPIRollup(
        period=period,
        asset_id=asset_id,
        scorecards=tuple(written),
        kpis=tuple(kpis),
        unassessable=dict(UNASSESSABLE_ROLES),
        unattributed_publications=tuple(unattributed),
        publications_considered=len(rows),
    )
