"""
The CMO's cascade kickoff: the one agent SESSION in Phase 5.

Why this one is a session and the other six are function calls
----------------------------------------------------------------
CLAUDE.md's cost rule reserves multi-agent deliberation for stages 1-2, which
run weekly and monthly, and requires stages 3-5 to be deterministic workflows
calling specialists as bounded functions. This call runs MONTHLY. It is the only
one in the phase on the deliberative side of that line, and it earns the
distinction with two things `run_structured_call` cannot give it:

  * the REQ-031 session fingerprint. `run_agent_stage` reads the SDK's session
    id, hashes it, logs the hash and drops the raw value. That is the only
    attribution this system keeps for an agent session, and the monthly call
    that sets binding portfolio constraints is the one where "which session
    decided this" is worth being able to ask.
  * `extra_allowed`. It ships `()` today -- Read/Grep/Glob is all it needs --
    but the parameter exists here and does not exist on the bounded path.

It is NOT an SDK subagent and there is no `agents=` anywhere. See
`agents/roster.py` for why the roadmap's "AgentDefinition" wording does not mean
the SDK type of that name.

`owns_transition=False`, and why
----------------------------------
This function runs INSIDE a stage body that `resume_run` claimed and will
complete. `run_agent_stage`'s default behaviour owns the terminal transition
itself, which would transition the same stage twice -- and on the failure path
the second transition would mark a dead-lettered stage 'completed'. So it is
driven with `owns_transition=False`: no transition here, an `AgentStageFailed`
raised on any non-success, and `resume_run` writes the single `dead_letter` row
with the full diagnostics interpolated into the exception message.

Prompt injection, and where the fold happens (T-05-01)
--------------------------------------------------------
`research_findings.summary` is derived from third-party text -- competitor
captions, trending hashtag identifiers, anything a stranger can create. It goes
into a prompt whose output becomes `constraints_json`, which every level below
is bound by. So findings text is folded to a single line before it enters the
prompt, through `research.digest.SingleLine` -- the SAME validator the digest
renderer uses, reached through a `TypeAdapter` rather than reimplemented. A
second copy of a control is the "two readings of one payload" defect this
project has already paid for.

Folding is not a claim to have solved prompt injection. It removes the
line-forging vector; the structural defence is that the model's answer must
survive `StrategyOutput` before it can become a row, and that a finding cannot
name a KPI outside the closed vocabulary no matter how it is phrased.
"""

from __future__ import annotations

import dataclasses
from decimal import Decimal
from typing import Any, Callable, Sequence

from pydantic import TypeAdapter

from agents.hypotheses import StrategyOutput
from agents.roster import spec_for
from db.client import log_event
from orchestrator.agent_stage import run_agent_stage
from research.digest import SingleLine
from strategy import (
    StrategyRow,
    cost_sink_for,
    insert_strategy,
    reserve_model_call,
    settle_reservation,
)

__all__ = [
    "CMO_AGENT_ROLE",
    "CMO_COST_RESERVATION_USD",
    "CMO_MAX_BUDGET_USD",
    "CMO_MODEL",
    "FindingRef",
    "build_cmo_prompt",
    "load_findings",
    "run_cmo_cascade",
    "sanitize_finding_text",
]

CMO_AGENT_ROLE = "cmo"

#: Read from the roster rather than restated, so CLAUDE.md's model table has one
#: point of contact with this call site.
CMO_MODEL = spec_for(CMO_AGENT_ROLE).model

#: The per-call ceiling handed to the SDK, which refuses past it. Chosen as a
#: BOUND, not as an estimate of what a call costs: nothing has measured a CMO
#: call yet, and a number invented to look like a measurement is the defect
#: 04-VERIFICATION caught. A monthly call is allowed to be expensive; this is
#: the point past which it is a runaway rather than a strategy.
CMO_MAX_BUDGET_USD = 0.75

#: What goes in the ledger BEFORE the call. Identical to the ceiling by
#: construction -- the SDK cannot exceed it, so the ledger reads high until the
#: measurement replaces it, and never low.
CMO_COST_RESERVATION_USD = Decimal(str(CMO_MAX_BUDGET_USD))

#: How many findings reach the prompt. A bound, not a preference: the prompt is
#: the variable tail of a cached prefix and an unbounded tail is an unbounded
#: per-call cost.
FINDINGS_LIMIT = 20

#: Per-finding character bound, applied after the single-line fold.
FINDING_CHARS = 400

_SINGLE_LINE = TypeAdapter(SingleLine)


def sanitize_finding_text(text: Any) -> str:
    """
    Fold third-party text to one line, through the canonical validator.

    `research.digest.SingleLine` folds C0, DEL, C1 (including NEL), U+2028 and
    U+2029 to spaces. Reached through a `TypeAdapter` so this module has no
    second copy of that character class -- if the digest's coverage is widened,
    this widens with it.
    """
    folded: str = _SINGLE_LINE.validate_python(str(text or ""))
    return folded.strip()[:FINDING_CHARS]


@dataclasses.dataclass(frozen=True)
class FindingRef:
    """One research finding, as it reaches the prompt and `evidence_refs`."""

    id: int
    source_type: str
    summary: str
    confidence: float | None


def load_findings(
    conn: Any, asset_id: int, *, limit: int = FINDINGS_LIMIT
) -> list[FindingRef]:
    """
    The most recent findings for one asset, sanitized, newest first.

    Portfolio-level findings (`asset_id IS NULL`) are included: §B5 makes the
    column nullable precisely because some research is not attributable to one
    asset, and the CMO is the portfolio-level reader.
    """
    rows = conn.execute(
        "SELECT id, source_type, summary, confidence FROM research_findings "
        "WHERE asset_id = %s OR asset_id IS NULL "
        "ORDER BY discovered_at DESC, id DESC LIMIT %s",
        (asset_id, limit),
    ).fetchall()
    return [
        FindingRef(
            id=int(row[0]),
            source_type=sanitize_finding_text(row[1]),
            summary=sanitize_finding_text(row[2]),
            confidence=None if row[3] is None else float(row[3]),
        )
        for row in rows
    ]


def build_cmo_prompt(asset_slug: str, findings: Sequence[FindingRef]) -> str:
    """
    Assemble the CMO prompt, static content first and variable content last.

    A caching decision, not a stylistic one: the cache is a PREFIX match, so
    anything that varies per run has to sit after everything that does not. The
    role charter is in `system_prompt` (byte-identical forever); the framing
    below is identical for every asset; the findings, which are the only part
    that changes, go last.

    A run with NO findings still produces a prompt, and the prompt SAYS there
    were none. The alternative -- an empty section that reads like a quiet
    month -- is the failure `research/tagging.py` calls out by name: a model
    handed nothing still answers, and nothing downstream can tell an answer
    derived from evidence from one derived from an empty string.
    """
    lines = [
        "Set this month's portfolio strategy.",
        "",
        "## What you are given",
        "Research findings collected by the research pipeline, newest first. "
        "Each carries the database row id it came from, in square brackets. "
        "Cite the ones you actually used.",
        "",
        "## What you must return",
        "A constraints object and at least one falsifiable hypothesis, per the "
        "schema. Nothing else is a strategy.",
        "",
        "## Asset",
        f"slug: {asset_slug}",
        "",
        "## Findings",
    ]
    if not findings:
        lines.append(
            "NONE. The research pipeline produced no findings for this asset. "
            "Say so in your narrative and set conservative constraints; do not "
            "invent evidence to justify a bolder one."
        )
    else:
        for finding in findings:
            confidence = (
                "" if finding.confidence is None else f" (confidence {finding.confidence})"
            )
            lines.append(
                f"- [#{finding.id}] {finding.source_type}{confidence}: "
                f"{finding.summary}"
            )
    return "\n".join(lines)


async def run_cmo_cascade(
    conn: Any,
    run_id: int,
    stage_id: int,
    asset_id: int,
    *,
    query_fn: Callable[..., Any] | None = None,
    findings: Sequence[FindingRef] | None = None,
) -> StrategyRow:
    """
    Drive the CMO session and write the portfolio strategy row.

    The caller must already hold the claimed stage -- `resume_run` does, which
    is the only way this is reached in production.

    Raises `AgentStageFailed` (from `run_agent_stage`, `owns_transition=False`)
    if the session produced nothing usable, INCLUDING the case where the answer
    was narrative that failed `StrategyOutput`. No `strategies` row is written
    on that path, because the row is written after the validated object exists
    and there is no other way to reach the INSERT.
    """
    spec = spec_for(CMO_AGENT_ROLE)
    findings = load_findings(conn, asset_id) if findings is None else list(findings)

    asset_slug = _asset_slug(conn, asset_id)
    prompt = build_cmo_prompt(asset_slug, findings)

    reservation = reserve_model_call(
        conn,
        asset_id=asset_id,
        agent_role=CMO_AGENT_ROLE,
        ref_id=f"strategy:cmo:{run_id}:{stage_id}",
        reserved_usd=CMO_COST_RESERVATION_USD,
    )

    try:
        output = await run_agent_stage(
            conn,
            run_id,
            stage_id,
            prompt,
            StrategyOutput,
            query_fn=query_fn,
            max_budget_usd=CMO_MAX_BUDGET_USD,
            extra_allowed=spec.extra_allowed,
            system_prompt=spec.system_prompt,
            model=spec.model,
            on_cost=cost_sink_for(conn, reservation),
            owns_transition=False,
        )
    finally:
        # In the `finally` so a failed call still records what it cost. A
        # session that came back `max_budget` spent the whole budget, and the
        # reservation standing at its ceiling is the honest record of that.
        settle_reservation(conn, reservation, run_id=run_id, stage_id=stage_id)

    assert output is not None  # owns_transition=False raises instead of None

    row = insert_strategy(
        conn,
        asset_id=asset_id,
        channel_id=None,
        level="portfolio",
        output=output,
        created_by_agent=CMO_AGENT_ROLE,
        evidence_refs=[f.id for f in findings],
    )
    log_event(
        conn,
        "strategy.cmo_cascade_started",
        run_id=run_id,
        stage_id=stage_id,
        asset_id=asset_id,
        strategy_id=row.id,
        findings=len(findings),
    )
    return row


def _asset_slug(conn: Any, asset_id: int) -> str:
    row = conn.execute(
        "SELECT slug FROM assets WHERE id = %s", (asset_id,)
    ).fetchone()
    if row is None:
        raise LookupError(
            f"no assets row with id {asset_id}. A strategy cannot be set for an "
            f"asset that does not exist, and REQ-009 meters per asset."
        )
    return str(row[0])
