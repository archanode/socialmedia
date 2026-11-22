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

The single ACCESSOR, and why it lives in the writer's module
--------------------------------------------------------------
`read_matured_post_scores` (Phase 8) is the typed reader `post_scores` never
had. `playbook` and `posteriors` each have one; this table did not, so Phase 8's
calibration job had nothing legal to call and the next hand at that seam would
have written a raw `SELECT ... FROM post_scores` inside `sandbox/`.

It lives HERE, in the module every AST scan already excludes by name, rather
than in a new module or in `sandbox/`. A second privileged module would be a
second exclusion to keep honest, and an exclusion is the one line of a scan that
nothing else checks. Reading these tables is legal everywhere -- see above -- so
a read-only function in the exempt module widens no permission that was not
already open. What it does buy is a NAMED path a later caller can be pointed at
instead of composing its own query.

The reader's contract is deliberately narrow, because a reader wide enough to be
convenient is a raw SELECT with a nicer import path:

  * `asset_id` is REQUIRED and keyword-only. There is no whole-table dump, and
    no positional call that could pass a publication id where an asset id goes.
  * `matured_at IS NOT NULL` is not optional and takes no parameter (REQ-004).
  * One statement, one `fetchall` -- Supabase is over the network and CLAUDE.md
    forbids chattering per row.
  * REQ-033: it supplies the MEASURED half of a calibration comparison and
    nothing else. It names no sandbox table, joins to none, and `MaturedPostScore`
    has no field a synthetic verdict could occupy. The defence is that there is
    nowhere to put one, not that something filters it out --
    `learning/evidence.py`'s field-absence pattern.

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

import dataclasses
import datetime as dt
import json
from typing import Any

import psycopg

from agents.roster import AGENT_ROLES, GROWTH_AGENT_ROLE

__all__ = [
    "AlreadyScored",
    "GROWTH_AGENT_ROLE",
    "MaturedPostScore",
    "NotTheScoringRole",
    "PublicationAssetAmbiguous",
    "ScorecardRefused",
    "SelfAssessmentRefused",
    "UnregisteredAgentRole",
    "read_matured_post_scores",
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
    engagement_rate: float | None = None,
    engagement_basis: str | None = None,
    comparators: int | None = None,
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

    `engagement_rate`, `engagement_basis` and `comparators` (migration 024)
    persist what scoring measures at maturation and previously dropped: the
    REQ-020 engagement rate WITH the denominator label that makes it one
    statistic rather than two (`learning.scoring.EngagementRate`'s argument,
    now enforced by a paired CHECK -- both present or both absent), and the
    size of the comparison set the percentile was ranked against (REQ-006's
    "a belief travels with its n", applied to a rank). All three default to
    None -- honestly absent for a post with no denominator -- and NULL is
    never a zero: a rate measured at 0.0 and a rate nobody could take are
    opposite pieces of news, the same discipline `composite_score` carries.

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
        "breakout, negative_signal_flag, negative_signal_unmeasurable, "
        "engagement_rate, engagement_basis, comparators) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "RETURNING publication_id",
        (
            publication_id,
            matured_at,
            percentile_rank,
            composite_score,
            breakout,
            negative_signal_flag,
            negative_signal_unmeasurable,
            engagement_rate,
            engagement_basis,
            comparators,
        ),
    ).fetchone()
    return int(row[0])


# ---------------------------------------------------------------------------
# The single ACCESSOR (Phase 8, REQ-033 / REQ-004)
# ---------------------------------------------------------------------------


class RescoreReasonRequired(ScorecardRefused):
    """A re-score must say why the old scores stopped being true."""

    reason = "rescore_reason_required"


def clear_post_scores_for_rescore(
    conn: psycopg.Connection,
    *,
    scored_by: str,
    publication_ids: list[int],
    reason: str,
) -> int:
    """
    Remove `post_scores` rows so they can be scored again. Returns rows removed.

    THE RE-SCORE POLICY `write_post_score` left open, decided by the operator on
    2026-11-22: a matured post MAY be re-scored, but only as a deliberate,
    named act -- never by a second write that happens to collide. The trigger
    was measured: until 407e837 the collector credited every post of a
    multi-post day with the account's whole-day total, so 338 of the 412 scores
    rested on numbers that were not the post's own.

    Growth & Analytics only (REQ-007), a reason is required, and the old rows
    are recorded verbatim in a `learning.post_scores_cleared` event before they
    go, so the prior scores stay auditable. Re-scoring still goes through
    `write_post_score`, and therefore through REQ-004's maturation rule in
    `score_publication`; nothing here sets a score.
    """
    _require_growth_is_grading(scored_by)
    if not str(reason or "").strip():
        raise RescoreReasonRequired(
            "Clearing scores needs a reason: a score that vanished without one "
            "is indistinguishable from a lost one."
        )
    ids = sorted({int(p) for p in publication_ids})
    if not ids:
        return 0
    old = conn.execute(
        "DELETE FROM post_scores WHERE publication_id = ANY(%s) "
        "RETURNING publication_id, matured_at, percentile_rank, composite_score, "
        "breakout, negative_signal_flag, engagement_rate, comparators",
        (ids,),
    ).fetchall()
    from db.client import log_event

    log_event(
        conn,
        "learning.post_scores_cleared",
        scored_by=scored_by,
        reason=reason.strip(),
        count=len(old),
        previous=[
            {
                "publication_id": int(r[0]),
                "matured_at": str(r[1]),
                "percentile_rank": r[2],
                "composite_score": r[3],
                "breakout": r[4],
                "negative_signal_flag": r[5],
                "engagement_rate": r[6],
                "comparators": r[7],
            }
            for r in old
        ],
    )
    return len(old)


class PublicationAssetAmbiguous(Exception):
    """
    A publication whose content item and whose channel belong to DIFFERENT
    assets.

    Deliberately NOT a `ScorecardRefused`. Every refusal above is a caller
    passing an argument this module will not accept, which is what `ValueError`
    means and what `except ScorecardRefused` is written to catch. This one is
    not the caller's fault at all: the arguments were fine and the ROWS
    disagree. Folding it into that hierarchy would let a caller's existing
    `except ScorecardRefused` swallow a data-integrity fault as a bad parameter,
    and the repair for a bad parameter is always to pass a different one.

    Raised rather than filtered. There are two columns in this schema that could
    answer "which asset is this score for" -- `content_items.asset_id` and
    `channels.asset_id` -- and `learning/agent_kpis.py` scopes by the channel
    while this reader scopes by the content item, per plan 08-02. They agree on
    every row this system can currently produce. If they ever stop agreeing, the
    row belongs to no asset in particular, and a calibration job comparing a
    per-asset prediction against it would be attributing a measured outcome to
    the wrong brand. Dropping such a row silently would hide that from both
    assets; REQ-013's identity isolation is exactly the thing that must not fail
    quietly.
    """

    reason = "publication_asset_ambiguous"


@dataclasses.dataclass(frozen=True)
class MaturedPostScore:
    """
    One MATURED `post_scores` row. Measured, never synthetic (REQ-033).

    Frozen, and with NEITHER `__bool__` NOR `__len__` -- the prohibition
    `learning.playbook.PlaybookEntry` carries, for its reason. Python's default
    makes every instance truthy, so `if record:` is uninformative rather than
    wrong, and nothing on this object can be mistaken for a yes/no verdict about
    a post. A `__bool__` reading `composite_score` would silently turn the
    measured zero below back into a falsy nothing.

    `matured_at` is non-optional and the annotation is honest: the only reader
    that constructs this type filters on maturity, so a row that reached here
    HAS matured. `percentile_rank` and `composite_score` ARE optional, because
    their columns are nullable and the difference matters more here than
    anywhere else in this module:

        composite_score = 0.0   a post that was measured and scored zero
        composite_score = None  a post nothing has scored

    Those are not the same fact and nothing in this file may collapse them. The
    zero is the most informative row a calibration job can hold -- it is the
    sandbox's worst miss on a post the sandbox liked -- and every idiom that
    loses it (`score or 0.0`, `if score:`, a `composite_score > 0` predicate)
    reads as defensive rather than as the deletion it is. This is REQ-006's "a
    belief must not be misreadable" discipline applied to a table that sits under
    REQ-007's looser standard, applied now because this reader is the FIRST
    caller and the cost of building it in is one conditional per field.

    `negative_signal_flag` and `negative_signal_unmeasurable` travel TOGETHER and
    the pairing is not optional. `negative_signal_flag` is `BOOLEAN NOT NULL
    DEFAULT false`, so "there was no negative signal" and "nothing in this system
    can measure one" are the same stored value -- and today it is always the
    second (REQ-019, migration 014; no negative signal is retrievable through the
    bridge provider at all). A reader that returned the flag alone would hand its
    caller a `false` that reads as a measurement nobody took, which is CLAUDE.md's
    central failure mode in miniature. Same argument `PlaybookEntry` makes for
    keeping `n_obs` beside `posterior_prob`.

    There is no field here for a sandbox verdict, a persona score or a predicted
    rank, and the absence is the defence (REQ-033) -- `learning/evidence.py`'s
    `OwnEvidence` establishes the pattern: the blended numbers are ABSENT, not
    merely unused. A caller wanting to compare a prediction against this record
    has to hold the prediction in its own object.
    """

    publication_id: int
    matured_at: dt.datetime
    percentile_rank: float | None
    composite_score: float | None
    breakout: bool
    negative_signal_flag: bool
    negative_signal_unmeasurable: bool
    #: Migration 024's persisted measurements. All three are None on rows
    #: written before that migration and on rows whose denominator never
    #: existed -- honestly absent, never zero, for `composite_score`'s
    #: reason above. `engagement_rate` and `engagement_basis` travel TOGETHER
    #: (a paired CHECK enforces it): a rate without its denominator label is
    #: two statistics wearing one number. `comparators` is the n behind
    #: `percentile_rank` -- a rank over 2 posts and one over 30 are different
    #: strengths of claim (REQ-006's discipline applied to a rank statistic).
    #: Still measured, never synthetic: nothing here is a field a sandbox
    #: verdict could occupy (REQ-033).
    engagement_rate: float | None = None
    engagement_basis: str | None = None
    comparators: int | None = None


def _row_to_matured_post_score(row: Any) -> MaturedPostScore:
    """
    Explicit `None if x is None else float(x)` on both nullable columns.

    Not `float(x or 0)` and not `x and float(x)`: the first turns a measured 0.0
    into a fabricated one and the second turns it into `0.0`'s own falsy self,
    so the defect survives a spot check that only ever looks at nonzero rows.
    """
    return MaturedPostScore(
        publication_id=int(row[0]),
        matured_at=row[1],
        percentile_rank=None if row[2] is None else float(row[2]),
        composite_score=None if row[3] is None else float(row[3]),
        breakout=bool(row[4]),
        negative_signal_flag=bool(row[5]),
        negative_signal_unmeasurable=bool(row[6]),
        engagement_rate=None if row[7] is None else float(row[7]),
        engagement_basis=None if row[8] is None else str(row[8]),
        comparators=None if row[9] is None else int(row[9]),
    )


def read_matured_post_scores(
    conn: psycopg.Connection, *, asset_id: int
) -> tuple[MaturedPostScore, ...]:
    """
    Every MATURED score for one asset, typed, in one round trip.

    The single ACCESSOR for `post_scores`. See the module docstring for why it
    lives in the writer's module and why its contract is this narrow.

    Returns a tuple rather than a list, for `read_playbook_entries`' reason: a
    caller that can mutate the result can build a "simplified" view of it, and
    the simplification that gets built is always the one that drops the fields
    that had to travel together.

    An asset with no matured scores returns `()`. That is the honest answer, and
    it is what every real call returns today -- production holds zero score rows.

    Raises
    ------
    TypeError                   -- `asset_id` is not an int. There is no
                                   `None`-means-every-asset spelling, because a
                                   whole-table read is the shape a later caller
                                   would reach for instead of narrowing.
    PublicationAssetAmbiguous   -- a returned row's content item and channel
                                   name different assets.
    """
    if isinstance(asset_id, bool) or not isinstance(asset_id, int):
        raise TypeError(
            f"asset_id={asset_id!r} is not an int. This reader is scoped to ONE "
            f"asset by construction: an unscoped read of every matured score in "
            f"the system has no legitimate caller, and REQ-013's identity "
            f"isolation is not something a default should be able to widen."
        )

    # ONE plain string literal and ONE round trip. Composed SQL near this table
    # is a Rule D violation in `tests/test_scorecard_writer.py`, and the rule is
    # right even though this module is excluded from it -- SQL a scanner cannot
    # read has to land in the same branch as SQL that violates. `fetchall`
    # rather than a query per row because Supabase is over the network (D-01):
    # chattering per row is the latency mistake CLAUDE.md names outright.
    #
    # `c.asset_id` is selected only to be COMPARED, never to scope: the scope is
    # the content item's asset, and the channel's is read so a disagreement
    # between them is raised instead of hidden. See `PublicationAssetAmbiguous`.
    rows = conn.execute(
        "SELECT s.publication_id, s.matured_at, s.percentile_rank, "
        "       s.composite_score, s.breakout, s.negative_signal_flag, "
        "       s.negative_signal_unmeasurable, s.engagement_rate, "
        "       s.engagement_basis, s.comparators, c.asset_id "
        "  FROM post_scores s "
        "  JOIN publications p ON p.id = s.publication_id "
        "  JOIN content_items i ON i.id = p.content_item_id "
        "  JOIN channels c ON c.id = p.channel_id "
        " WHERE s.matured_at IS NOT NULL "
        "   AND i.asset_id = %s "
        " ORDER BY s.publication_id",
        (asset_id,),
    ).fetchall()

    ambiguous = [int(row[0]) for row in rows if int(row[10]) != asset_id]
    if ambiguous:
        raise PublicationAssetAmbiguous(
            f"publication(s) {ambiguous} have a content item under asset "
            f"{asset_id} and a channel under a different asset. A measured "
            f"outcome that belongs to no asset in particular cannot be "
            f"attributed to one, and returning it scoped to either would hand a "
            f"per-asset comparison the wrong brand's result."
        )

    return tuple(_row_to_matured_post_score(row) for row in rows)
