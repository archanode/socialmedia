"""
The Team view's typed, asset-scoped reader (D-63.1, Criterion 2).

Read-only, and structurally so: this module writes NOTHING. It imports no
writer from `learning.scorecards`, `learning.playbook` or
`learning.posteriors`, and `tests/test_dashboard_writer.py` (Plan 09-01) walks
`dashboard/` -- not this module -- for exactly that reason. This module lives
beside `learning/scorecards.py` and `learning/agent_kpis.py`, the same tier,
under the same "no `dashboard/` import of this module's SQL" discipline
`dashboard/routes/health.py` established: `dashboard/routes/team.py` calls
`read_team` and opens no SQL of its own.

WHY `pipeline_stages` IS NOT THE SOURCE FOR "DECISIONS TAKEN"
-----------------------------------------------------------------
`pipeline_stages` has no `agent_role` column at all (`db/migrations/
001_ops_core.sql`). One stage covers several agents' work at once -- a single
`strategy_tactics` stage row covers four specialists' calls in one INSERT. The
real per-agent record lives in `strategies.created_by_agent` and
`tactics.owner_agent`, both `NOT NULL`, and that is what this reader queries.

F-1: CRITIQUE IS PERSISTED, BUT ASYMMETRIC, AND THIS MODULE IS WHERE THAT
GETS SAID OUT LOUD
-----------------------------------------------------------------------------
`strategy/critique.py::critique_draft` runs ONCE per pipeline run, against the
PORTFOLIO strategy only (`orchestrator/stages/strategy_stage.py::run_critique`),
judged by exactly `agents.roster.critic_roles()` -- the five roles that are
NOT `cmo`/`smm`. Those five give critique; they never receive it in this
cascade, because their own tactics are never reviewed by any critique round.
That is not a cold-start artefact and not a bug -- it is the honest shape of a
single-round, portfolio-level design (05-04). `TeamMemberSummary.critique_status`
is the closed-vocabulary field that lets the Team view render this as an
explicit statement rather than as an indistinguishable empty panel:

  * `not_critiqued_by_design` -- one of the five critic-only roles. STRUCTURAL,
    never conflated with "nothing happened yet".
  * `no_strategy_yet`         -- `cmo`/`smm` has authored nothing (in scope).
  * `awaiting_critique`       -- `cmo`/`smm` has authored a strategy, but no
    `strategy_critique` stage has completed for that strategy's run.
  * `critiqued`               -- a `strategy_critique` stage completed for
    that strategy's run; `critique_verdicts` carries the round's verdicts.

`awaiting_critique` is a fourth state beyond the three the plan sketched as
examples ("e.g."), added because "a strategy exists but nothing has reviewed
it yet" and "nothing has ever been authored" are different facts an operator
would act on differently, and collapsing them would recreate exactly the
kind of empty-state conflation F-1 exists to avoid.

The join is BY RUN, never by re-deriving agent attribution from
`pipeline_stages` alone (it has none to derive). `strategies.run_id`
(migration 010) ties a strategy row to the `pipeline_runs` execution that
wrote it; a `strategy_critique` stage row shares that same `run_id`. Attached
this way, `smm`'s own asset/channel-level constraints are shown against the
SAME round's pass/block outcome that gated whether that run's whole cascade
proceeded -- honest at the RUN level -- even though the verdicts' own domain
slices describe the portfolio draft specifically
(`orchestrator/stages/strategy_stage.py::NOT_REVIEWED_REFUSAL` says this
plainly: the round reviews the portfolio draft only). The Team view's template
does not claim otherwise; see `dashboard/templates/team_section.html`.

GROWTH'S TWO STRUCTURAL ABSENCES
-----------------------------------
Growth & Analytics writes no `strategies`/`tactics` row at all --
`agents.roster.tactic_roles()` excludes it BY SCHEMA, because its roster entry
returns a `CritiqueVerdict`, not a `TacticOutput`. Its "decision" is the
scorecards it writes for others, so `decisions` is structurally `()` for this
role, same as the five critic-only roles' `critique_verdicts`.

Growth also cannot receive a scorecard of its own:
`learning.scorecards.write_scorecard` raises `SelfAssessmentRefused` on that
row (REQ-007), so `agent_scorecards` will never hold a `growth_analytics` row.
`learning.agent_kpis.UNASSESSABLE_ROLES` names the reason, and this reader
copies it onto Growth's `unassessable_reason` UNCONDITIONALLY -- not read from
the database, because there is no database state that could ever populate it;
the reason is a fact about the write path itself. An oversight mechanism that
cannot assess itself is a fact the operator should see, never a gap in a
table.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

import psycopg

from agents.roster import AGENT_ROLES, AUTHORING_ROLES, ROSTER, critic_roles, tactic_roles
from learning.agent_kpis import UNASSESSABLE_ROLES

__all__ = [
    "CRITIQUE_STATUS_AWAITING_CRITIQUE",
    "CRITIQUE_STATUS_CRITIQUED",
    "CRITIQUE_STATUS_NOT_CRITIQUED_BY_DESIGN",
    "CRITIQUE_STATUS_NO_STRATEGY_YET",
    "CRITIQUE_STATUSES",
    "STAGE_STRATEGY_CRITIQUE",
    "TeamMemberSummary",
    "read_team",
]

#: The critic-only roles' structural state -- never conflated with cold start.
CRITIQUE_STATUS_NOT_CRITIQUED_BY_DESIGN = "not_critiqued_by_design"
#: cmo/smm, this asset, has authored nothing at all.
CRITIQUE_STATUS_NO_STRATEGY_YET = "no_strategy_yet"
#: cmo/smm has authored a strategy; no critique round has completed for its run.
CRITIQUE_STATUS_AWAITING_CRITIQUE = "awaiting_critique"
#: A `strategy_critique` stage completed for that strategy's run.
CRITIQUE_STATUS_CRITIQUED = "critiqued"

#: The closed vocabulary, in the order a reader would want to reason about it.
CRITIQUE_STATUSES = (
    CRITIQUE_STATUS_NOT_CRITIQUED_BY_DESIGN,
    CRITIQUE_STATUS_NO_STRATEGY_YET,
    CRITIQUE_STATUS_AWAITING_CRITIQUE,
    CRITIQUE_STATUS_CRITIQUED,
)

STAGE_STRATEGY_CRITIQUE = "strategy_critique"


@dataclasses.dataclass(frozen=True)
class TeamMemberSummary:
    """
    One agent's row on the Team view. Frozen, matching `MaturedPostScore`'s
    and `AgentKPIRollup`'s convention in this codebase: a mutable result
    invites a caller-built "simplified" view that silently drops a field that
    had to travel with the rest -- `critique_status` without
    `critique_verdicts`, or `unassessable_reason` dropped because a caller's
    happy path never reads it.

    `decisions` is a tuple of small dicts rather than a further dataclass --
    a `strategies` row and a `tactics` row have different natural fields
    (`level`/`channel_id` vs. `target_kpi`/`mechanism`/`eval_window_days`), and
    forcing one shape onto both would either drop fields or grow optional ones
    nobody reads for the other kind. Each dict carries `"kind"`
    (`"strategy"` or `"tactic"`) so a template or caller can tell them apart
    without inferring it from which keys happen to be present.
    """

    agent_role: str
    decisions: tuple[dict[str, Any], ...]
    scorecard: dict[str, Any] | None
    critique_status: str
    critique_verdicts: tuple[dict[str, Any], ...]
    unassessable_reason: str | None


def _as_dict(value: Any) -> dict[str, Any]:
    """
    `output_json`/`kpi_json` (JSONB) is usually adapter-decoded to a `dict`
    already; a raw connection or a stale adapter registration can still hand
    back the JSON text as a `str` (`orchestrator/stages/research_stage.py::
    collected_skips` hits the identical case and handles it the same way).
    `None` and anything that fails to parse become `{}` -- an absent or
    unreadable payload is the same "nothing to show" state as a NULL column,
    never an exception a read-only view surfaces to an operator's phone.
    """
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return {}
        return parsed if isinstance(parsed, dict) else {}
    return {}


def _as_list(value: Any) -> list[Any]:
    """
    `hypotheses_json` as a list, whatever the adapter handed back.

    The sibling of `_as_dict` and for the same reason: JSONB usually arrives
    decoded, and a raw connection or a stale adapter registration can still
    return the JSON text. A hypotheses column that silently rendered as an
    empty list would hide REQ-011's whole point on the one surface built to
    show it.
    """
    if isinstance(value, list):
        return value
    if isinstance(value, str):
        try:
            parsed = json.loads(value)
        except json.JSONDecodeError:
            return []
        return parsed if isinstance(parsed, list) else []
    return []


def _strategy_decisions(
    conn: psycopg.Connection, *, asset_id: int | None, roles: tuple[str, ...]
) -> dict[str, list[dict[str, Any]]]:
    """
    Every `strategies` row authored by one of `roles`, newest first per role.

    `cmo` authors `level='portfolio'` and `smm` authors `level IN ('asset',
    'channel')` (`agents/roster.py::AUTHORING_ROLES`; RESEARCH.md's own SQL
    citation) -- both are covered by filtering on `created_by_agent` alone,
    since neither role ever authors the other's level.
    """
    rows = conn.execute(
        "SELECT id, level, channel_id, created_by_agent, created_at, run_id, "
        "       status, constraints_json, hypotheses_json "
        "  FROM strategies "
        " WHERE created_by_agent = ANY(%s) "
        "   AND (%s::bigint IS NULL OR asset_id = %s::bigint) "
        " ORDER BY created_by_agent, created_at DESC",
        (list(roles), asset_id, asset_id),
    ).fetchall()

    by_role: dict[str, list[dict[str, Any]]] = {role: [] for role in roles}
    for row in rows:
        role = str(row[3])
        by_role.setdefault(role, []).append(
            {
                "kind": "strategy",
                "id": int(row[0]),
                "level": str(row[1]),
                "channel_id": None if row[2] is None else int(row[2]),
                "created_at": row[4],
                "run_id": None if row[5] is None else int(row[5]),
                "status": str(row[6]),
                # The strategy ITSELF, not a pointer to it. The view read
                # "strategy #5 (level: portfolio)" until 2026-09-10, which
                # names a row without saying anything a reader came for -- the
                # operator's words were "instead of writing for example strategy
                # #5 (level: portfolio), i want to see what is that actual
                # strategy". `constraints_json` is what binds every level below;
                # `hypotheses_json` is REQ-011's falsifiable claim, which is the
                # part that can turn out to be WRONG and therefore the part
                # worth reading.
                "constraints": _as_dict(row[7]),
                "hypotheses": _as_list(row[8]),
            }
        )
    return by_role


def _tactic_decisions(
    conn: psycopg.Connection, *, asset_id: int | None, roles: tuple[str, ...]
) -> dict[str, list[dict[str, Any]]]:
    """
    Every `tactics` row owned by one of `roles`, newest first per role.

    Scoped through `tactics.strategy_id -> strategies.asset_id` -- `tactics`
    itself carries no `asset_id` column (`db/migrations/002_full_schema.sql`).
    `roles` is `agents.roster.tactic_roles()`, which already excludes
    `growth_analytics` BY SCHEMA (its roster entry returns a `CritiqueVerdict`,
    not a `TacticOutput`), so this function never queries for a role that
    could not legitimately appear in the result.
    """
    rows = conn.execute(
        "SELECT t.id, t.owner_agent, t.target_kpi, t.mechanism, "
        "       t.eval_window_days, t.created_at "
        "  FROM tactics t "
        "  JOIN strategies s ON s.id = t.strategy_id "
        " WHERE t.owner_agent = ANY(%s) "
        "   AND (%s::bigint IS NULL OR s.asset_id = %s::bigint) "
        " ORDER BY t.owner_agent, t.created_at DESC",
        (list(roles), asset_id, asset_id),
    ).fetchall()

    by_role: dict[str, list[dict[str, Any]]] = {role: [] for role in roles}
    for row in rows:
        role = str(row[1])
        by_role.setdefault(role, []).append(
            {
                "kind": "tactic",
                "id": int(row[0]),
                "target_kpi": row[2],
                "mechanism": row[3],
                "eval_window_days": None if row[4] is None else int(row[4]),
                "created_at": row[5],
            }
        )
    return by_role


def _scorecards(
    conn: psycopg.Connection, *, asset_id: int | None, roles: tuple[str, ...]
) -> dict[str, dict[str, Any]]:
    """
    Each role's MOST RECENT `agent_scorecards` row, one round trip.

    `DISTINCT ON (agent_role)` with a matching `ORDER BY` is the "current
    value" idiom `ops/graduation.py::_AUTONOMY_PANEL_SQL`'s `LEFT JOIN
    LATERAL ... ORDER BY ... LIMIT 1` establishes for this codebase, done here
    at the set level since every role is being read at once. `asset_id` is
    matched EXACTLY when given, never `IS NULL` as well -- a portfolio-wide
    scorecard (`agent_scorecards.asset_id IS NULL`, legitimately written per
    RESEARCH.md's Pattern 3) is a different fact than an asset-scoped one, and
    showing it under a specific asset's card would be exactly the unlabelled
    leak D-66 exists to forbid. It still appears in the unscoped (whole
    portfolio) render, where `asset_id` is `None` and this predicate is `TRUE`.
    """
    rows = conn.execute(
        "SELECT DISTINCT ON (agent_role) "
        "       agent_role, period, kpi_json, verdict, created_at "
        "  FROM agent_scorecards "
        " WHERE agent_role = ANY(%s) "
        "   AND (%s::bigint IS NULL OR asset_id = %s::bigint) "
        " ORDER BY agent_role, created_at DESC",
        (list(roles), asset_id, asset_id),
    ).fetchall()

    return {
        str(row[0]): {
            "period": row[1],
            "kpi_json": _as_dict(row[2]),
            "verdict": row[3],
            "created_at": row[4],
        }
        for row in rows
    }


def _critique_output_by_run(
    conn: psycopg.Connection, *, run_ids: set[int]
) -> dict[int, dict[str, Any]]:
    """
    The completed `strategy_critique` stage's `output_json`, keyed by `run_id`.

    `ORDER BY run_id, id` and "last one wins" in the loop below: a run has at
    most one `strategy_critique` stage under normal operation, but a resumed
    or retried stage can in principle leave more than one row, and the
    NEWEST is the one whose outcome actually gated that run's promotion
    (`orchestrator/stages/strategy_stage.py::_activate_the_critiqued_draft`).
    A row with a NULL `output_json` (stage created but not yet completed) is
    skipped rather than treated as "critiqued with nothing to show".
    """
    if not run_ids:
        return {}
    rows = conn.execute(
        "SELECT run_id, output_json "
        "  FROM pipeline_stages "
        " WHERE stage_name = %s AND run_id = ANY(%s) "
        " ORDER BY run_id, id",
        (STAGE_STRATEGY_CRITIQUE, list(run_ids)),
    ).fetchall()

    by_run: dict[int, dict[str, Any]] = {}
    for run_id, output_json in rows:
        if output_json is None:
            continue
        by_run[int(run_id)] = _as_dict(output_json)
    return by_run


def read_team(
    conn: psycopg.Connection, *, asset_id: int | None
) -> tuple[TeamMemberSummary, ...]:
    """
    All seven agents, in roster order, whatever the database holds.

    `asset_id=None` means the whole portfolio, matching
    `dashboard.asset_scope.resolve_selected_asset`'s convention -- there is no
    `TypeError`-on-`None` here (unlike `learning.scorecards.
    read_matured_post_scores`, whose contract forbids an unscoped read):
    the Team view's own unscoped render is a legitimate, labelled state
    (D-66), not a widened permission.

    A role with zero `strategies`/`tactics` rows still gets an entry -- a
    cold-start database (today's production state: zero `strategies`, zero
    `tactics`, zero `agent_scorecards`) returns all seven, each with
    `decisions=()`, `scorecard=None`, and the correct `critique_status`. That
    is a PASSING case, not a degraded one.
    """
    if asset_id is not None and (
        isinstance(asset_id, bool) or not isinstance(asset_id, int)
    ):
        raise TypeError(
            f"asset_id={asset_id!r} is not an int or None. `None` is the "
            f"legitimate whole-portfolio spelling this reader accepts; "
            f"anything else that is not a plain int is neither that nor a "
            f"real asset id."
        )

    strategy_by_role = _strategy_decisions(
        conn, asset_id=asset_id, roles=AUTHORING_ROLES
    )
    tactic_by_role = _tactic_decisions(
        conn, asset_id=asset_id, roles=tactic_roles()
    )
    scorecard_by_role = _scorecards(conn, asset_id=asset_id, roles=AGENT_ROLES)

    run_ids = {
        decision["run_id"]
        for role in AUTHORING_ROLES
        for decision in strategy_by_role.get(role, ())
        if decision["run_id"] is not None
    }
    critique_output_by_run = _critique_output_by_run(conn, run_ids=run_ids)

    critics = set(critic_roles())

    members: list[TeamMemberSummary] = []
    for spec in ROSTER:
        role = spec.agent_role
        scorecard = scorecard_by_role.get(role)
        unassessable_reason = UNASSESSABLE_ROLES.get(role)

        if role in AUTHORING_ROLES:
            decisions = tuple(strategy_by_role.get(role, ()))
            if not decisions:
                critique_status = CRITIQUE_STATUS_NO_STRATEGY_YET
                critique_verdicts: tuple[dict[str, Any], ...] = ()
            else:
                run_id = decisions[0]["run_id"]  # newest authored strategy
                output_json = (
                    critique_output_by_run.get(run_id)
                    if run_id is not None
                    else None
                )
                if output_json is None:
                    critique_status = CRITIQUE_STATUS_AWAITING_CRITIQUE
                    critique_verdicts = ()
                else:
                    critique_status = CRITIQUE_STATUS_CRITIQUED
                    critique_verdicts = tuple(output_json.get("verdicts") or [])
        else:
            assert role in critics, (
                f"{role!r} is neither an authoring role nor a critic role; "
                f"AGENT_ROLES must equal AUTHORING_ROLES | critic_roles()."
            )
            decisions = tuple(tactic_by_role.get(role, ()))
            critique_status = CRITIQUE_STATUS_NOT_CRITIQUED_BY_DESIGN
            critique_verdicts = ()

        members.append(
            TeamMemberSummary(
                agent_role=role,
                decisions=decisions,
                scorecard=scorecard,
                critique_status=critique_status,
                critique_verdicts=critique_verdicts,
                unassessable_reason=unassessable_reason,
            )
        )

    return tuple(members)
