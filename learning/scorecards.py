"""
REQ-007's enforcement point: the ONLY module that writes `agent_scorecards`
or `post_scores`.

Why a Python chokepoint and not a database grant
--------------------------------------------------
The obvious enforcement tier for "role X may write table Y" is Postgres itself.
It is ruled out here by a fact about this stack, not by preference.
`db/client.py`'s own module docstring, quoted verbatim:

    Supabase's service-role credential carries the BYPASSRLS attribute, so Row
    Level Security policies are *never evaluated* for this connection -- not
    evaluated and passed, not evaluated at all.

So an RLS policy on these two tables would be decorative. The alternative --
a second, differently-privileged Postgres role on its own connection -- is a
direct contradiction of D-05, which makes `db/client.py` the one place in this
codebase where a connection may be constructed, and which every guard in the
tree (spend cap, invariants, outbox) depends on being true.

The tier is therefore the same one D-05, REQ-025 and REQ-026 already use: one
Python module, plus a static scan asserting nothing outside it writes these
tables. `tests/test_scorecard_writer.py` is that scan, modelled on
`tests/test_audio_rights.py`.

Concretely, what the scan refuses anywhere else in the tree: an
`INSERT INTO post_scores`, an `UPDATE agent_scorecards`, a
`DELETE FROM post_scores`, or a `TRUNCATE agent_scorecards` in a Phase 6
backfill script -- the last one being the same violation wearing a maintenance
hat. Reading either table is legal everywhere; Phase 6's consumers do it
constantly, and a rule that forbade reading is a rule that gets routed around.

REQ-007 has TWO clauses and they fail differently
---------------------------------------------------
REQUIREMENTS.md's verification text asks for two things, and they look like
restatements of each other. They are not.

  1. "no `AgentDefinition` other than Growth & Analytics has write access" --
     a claim about WHO CALLS. Enforced by the AST scan: no other module can
     contain the write at all.

  2. "Growth cannot write its own scorecard row through the same path it
     writes others'" -- a claim about WHOSE ROW IS WRITTEN. Enforced below by
     `SelfAssessmentRefused`, keyed on the `agent_role` of the ROW.

Clause 2 is the one that is easy to get wrong, and the wrong version is easy to
mistake for the right one: **checking who called cannot catch Growth grading
Growth.** When Growth is the caller, a caller-identity check passes -- Growth is
the legitimate scorer, it is supposed to be calling this function. The only
check that can refuse the self-grade is one that reads the row's own subject.
`scored_by` therefore exists on both functions and is deliberately NOT what the
self-assessment refusal consults; `tests/test_scorecard_writer.py` drives
`scored_by=GROWTH_AGENT_ROLE, agent_role=GROWTH_AGENT_ROLE` -- the most
privileged caller there is, writing its own row -- and requires a refusal.

What `scored_by` is, and what it is not
-----------------------------------------
`scored_by` is the caller DECLARING which role is doing the grading. It is not
authentication: a caller that lies about it is not detected here, and cannot be,
because this process has no notion of an authenticated agent identity. It is
worth a parameter anyway for two reasons. It makes every call site say out loud
which role is grading, so a non-Growth scoring path is visible in review rather
than inferable from imports; and it turns clause 1 into something a caller can
be refused for at runtime rather than only at scan time. The scan remains the
enforcement tier for clause 1. This is a legibility control layered on top of
it, and no test in this repository claims it proves clause 1.

Roles come from the roster, never from a string
-------------------------------------------------
Both role parameters are validated against `agents.roster.AGENT_ROLES`, the
closed vocabulary derived from `agents.hypotheses.AgentRole`. A free-string role
is refused BEFORE any SQL runs. T-05-11: a scorecard filed under a role nobody
registered is an unmeasured verdict wearing a name that will never be
reconciled against a real agent -- it reads as measured forever.

The re-scoring boundary, deferred to Phase 6
----------------------------------------------
`write_post_score` refuses a `publication_id` that already carries a score row.
It does not update it, and there is no `force` parameter. `post_scores`'
primary key IS `publication_id` (one score row per publication, per Brief §B5),
so "score it again" is a real question with a real answer -- but the answer
depends on REQ-004's maturation window and REQ-023's symmetric
promotion/demotion, neither of which exists yet. An `ON CONFLICT DO UPDATE`
written today would be Phase 6's policy chosen by whoever typed this file, and
it would be chosen invisibly. A refusal is the honest placeholder: it makes the
second write a decision somebody has to come back and make.
"""

from __future__ import annotations

import json
from typing import Any

import psycopg

from agents.roster import AGENT_ROLES, GROWTH_AGENT_ROLE

__all__ = [
    "AlreadyScored",
    "GROWTH_AGENT_ROLE",
    "NotTheScoringRole",
    "ScorecardRefused",
    "SelfAssessmentRefused",
    "UnregisteredAgentRole",
    "write_post_score",
    "write_scorecard",
]


class ScorecardRefused(ValueError):
    """
    Base of this module's refusals, so a caller can write one `except`.

    A `ValueError` rather than a bespoke hierarchy root: every one of these is a
    caller passing an argument this function will not accept, which is what
    `ValueError` means. `reason` is machine-readable for the same argument
    `publish/guard.PublishRefused` makes -- a caller forced to parse a message
    string is a caller whose behaviour changes when somebody rewords a sentence.
    """

    reason = "scorecard_refused"


class UnregisteredAgentRole(ScorecardRefused):
    """
    A role string outside `agents.roster.AGENT_ROLES`.

    Raised before any SQL. The order is load-bearing and is mutation-tested:
    validating after the INSERT would leave the row in the table and the
    exception in the log, which is the worst of both -- a verdict recorded under
    an unregistered name plus an error nobody can act on.
    """

    reason = "unregistered_agent_role"


class NotTheScoringRole(ScorecardRefused):
    """
    `scored_by` is a registered role, but it is not Growth & Analytics.

    REQ-007's first clause at the function boundary. See the module docstring on
    what this is and is not: the enforcement tier for "who calls" is the AST
    scan in `tests/test_scorecard_writer.py`; this makes the call site declare
    itself.
    """

    reason = "not_the_scoring_role"


class SelfAssessmentRefused(ScorecardRefused):
    """
    REQ-007's second clause: Growth may not be graded through the path it grades
    others with.

    NOT a subclass of `NotTheScoringRole`, and the separation is the point. The
    two refusals answer different questions -- "is the caller allowed to grade?"
    and "is this row allowed to exist?" -- and a caller that collapsed them
    would report a self-grade as a permissions problem, which is the reading
    that invites somebody to fix it by widening permissions.
    """

    reason = "self_assessment_refused"


class AlreadyScored(ScorecardRefused):
    """
    A `post_scores` row already exists for this publication.

    See the module docstring's re-scoring boundary. Refused rather than updated,
    because the update policy is Phase 6's decision and writing one now would
    make it silently.
    """

    reason = "already_scored"


def _require_registered(role: Any, *, field: str) -> str:
    if not isinstance(role, str) or role not in AGENT_ROLES:
        raise UnregisteredAgentRole(
            f"{field}={role!r} is not in the closed role vocabulary "
            f"{AGENT_ROLES}. REQ-007 grades REGISTERED agents; a verdict filed "
            f"under a name nobody registered can never be reconciled against a "
            f"real agent, so it reads as measured forever. Roles are defined "
            f"once, in agents/hypotheses.py's AgentRole literal."
        )
    return role


def _require_growth_is_grading(scored_by: Any) -> str:
    role = _require_registered(scored_by, field="scored_by")
    if role != GROWTH_AGENT_ROLE:
        raise NotTheScoringRole(
            f"scored_by={role!r} may not write a grade. REQ-007: Growth & "
            f"Analytics ({GROWTH_AGENT_ROLE!r}) scores every post and every "
            f"agent, and self-assessment never triggers a change -- measured "
            f"external KPIs do."
        )
    return role


def write_scorecard(
    conn: psycopg.Connection,
    *,
    scored_by: str,
    agent_role: str,
    asset_id: int | None,
    period: str,
    kpi_json: dict,
    verdict: str | None = None,
) -> int:
    """
    Write one `agent_scorecards` row. Returns its id.

    Keyword-only, for `enforce_publish_invariants`' reason: `scored_by` and
    `agent_role` are two strings from the same vocabulary, and positionally
    swapping them would file the grade against the grader with no type error to
    show for it -- which is precisely the row this function exists to refuse,
    arriving by accident instead of on purpose.

    Raises
    ------
    UnregisteredAgentRole  -- either role is outside `AGENT_ROLES`.
    NotTheScoringRole      -- `scored_by` is not Growth & Analytics.
    SelfAssessmentRefused  -- `agent_role` IS Growth & Analytics (REQ-007).

    The checks run in that order and all of them run BEFORE the INSERT.
    """
    _require_growth_is_grading(scored_by)
    subject = _require_registered(agent_role, field="agent_role")

    if subject == GROWTH_AGENT_ROLE:
        raise SelfAssessmentRefused(
            f"{GROWTH_AGENT_ROLE!r} cannot receive a scorecard through the path "
            f"it uses to grade every other role (REQ-007: agents never grade "
            f"themselves). This refusal reads the ROW's agent_role, not the "
            f"caller's, because when Growth grades Growth the caller is the "
            f"legitimate one -- a caller check passes and only this one can "
            f"refuse. Growth's own oversight, if this system is to have any, "
            f"has to come from a mechanism that is not Growth; nothing in this "
            f"module provides one, and adding a bypass here would be the "
            f"self-assessment REQ-007 forbids wearing an override's face."
        )

    row = conn.execute(
        "INSERT INTO agent_scorecards "
        "(agent_role, asset_id, period, kpi_json, verdict) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (subject, asset_id, period, json.dumps(kpi_json, default=str), verdict),
    ).fetchone()
    return int(row[0])


def write_post_score(
    conn: psycopg.Connection,
    *,
    scored_by: str,
    publication_id: int,
    matured_at: Any = None,
    percentile_rank: float | None = None,
    composite_score: float | None = None,
    breakout: bool = False,
    negative_signal_flag: bool = False,
    negative_signal_unmeasurable: bool = False,
) -> int:
    """
    Write one `post_scores` row. Returns the publication id it is keyed on.

    There is no `agent_role` parameter here and the absence is deliberate.
    `post_scores` has no `agent_role` column (Brief §B5; migration 002) -- it
    scores a PUBLICATION, not an agent. A parameter named `agent_role` on this
    function would be validated and then discarded, and a parameter that never
    reaches the row is a parameter nothing can enforce. The role discipline that
    IS meaningful on this table is who may write it, which is what `scored_by`
    carries.

    `matured_at` is accepted and passed through rather than defaulted to now():
    REQ-004 forbids scoring before the maturation window closes, and a score row
    whose maturity timestamp was filled in by the writer is a row that cannot be
    audited against that rule. Phase 6 supplies the observed value.

    `negative_signal_unmeasurable` (migration 014) is the typed absence beside
    `negative_signal_flag`. That flag is BOOLEAN NOT NULL DEFAULT false, so
    "there was no negative signal" and "nothing in this system can measure one"
    are the same stored value -- and today it is always the second: no negative
    signal (hide rate, not-interested rate, unfollow) is retrievable through the
    bridge provider at all. A row recording only `false` asserts a measurement
    that was never taken. Same instrument as `metrics_state_reason`'s UNVERIFIED
    and `research/youtube.py`'s NULL trend columns: an absence that says so.

    Raises
    ------
    UnregisteredAgentRole  -- `scored_by` is outside `AGENT_ROLES`.
    NotTheScoringRole      -- `scored_by` is not Growth & Analytics.
    AlreadyScored          -- this publication already has a score row.
    """
    _require_growth_is_grading(scored_by)

    existing = conn.execute(
        "SELECT composite_score FROM post_scores WHERE publication_id = %s",
        (publication_id,),
    ).fetchone()
    if existing is not None:
        raise AlreadyScored(
            f"publication {publication_id} already has a post_scores row "
            f"(composite_score={existing[0]!r}). This function refuses rather "
            f"than updating: post_scores' primary key IS publication_id, so a "
            f"second write is a re-score, and whether a matured post may be "
            f"re-scored depends on REQ-004's maturation window and REQ-023's "
            f"symmetric promotion/demotion -- neither of which exists yet. "
            f"Phase 6 makes that decision explicitly; this module will not make "
            f"it by default."
        )

    row = conn.execute(
        "INSERT INTO post_scores "
        "(publication_id, matured_at, percentile_rank, composite_score, "
        "breakout, negative_signal_flag, negative_signal_unmeasurable) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING publication_id",
        (
            publication_id,
            matured_at,
            percentile_rank,
            composite_score,
            breakout,
            negative_signal_flag,
            negative_signal_unmeasurable,
        ),
    ).fetchone()
    return int(row[0])
