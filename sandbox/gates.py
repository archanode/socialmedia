"""
The persona-judgment engine, and the ONE module allowed to write
`sandbox_verdicts`.

Shape copied from `generation/qa_gates.py`, authority deliberately not
-----------------------------------------------------------------------
This module mirrors `run_gates`' shape -- a frozen result record, a `classifier`
seam with one production default, a bounded schema-constrained call per
question -- and copies none of its power. REQ-018 names a CLOSED five-gate set
over the media, and `qa_gates.py` has already solved "a related verdict that
must not join that set" once, for `COMPLIANCE_KEY`.

Read that precedent PRECISELY, because it is a close analogy and not an exact
one: `qa_gates.all_passed` DOES consult `COMPLIANCE_KEY` and fails on it when it
is present. The sandbox must NOT behave that way. What is being copied is the
structural half -- a verdict recorded under its own key, outside `GATE_ORDER` --
and not the participation in `all_passed`. Under D-61 the sandbox is ADVISORY:
it returns a rejecting verdict that persists and surfaces, and it never stops a
post. `generation/pipeline.py` never reads this module's return value when it
computes `is_selected`, and
`tests/test_sandbox_pipeline.py::test_the_sandbox_verdict_does_not_gate_selection`
asserts that on the expression itself.

REQ-033, stated here because this is the module that could break it
--------------------------------------------------------------------
A sandbox verdict is a PRE-FILTER and a PRIOR. It is never a KPI. Nothing in
this package may write `post_scores`, `agent_scorecards`, `posteriors` or
`playbook`, nothing may activate a strategy, and nothing may advance REQ-005's
observation counter. This module names those four tables in order to forbid
them -- prose, which `tests/test_sandbox_writer.py` excludes on purpose, because
a scan whose only fix is "stop explaining the rule" is a scan that deletes the
rule.

Every row this module writes carries `provenance = 'sandbox'` explicitly. The
column has no DEFAULT (migration 018), so a writer that forgets gets a NOT NULL
violation rather than a row that reads as measured evidence forever.

Cost, and why the ledger row comes FIRST
-----------------------------------------
D-62 sets the panel at 15-20 personas per post, so this is the most call-dense
stage in the system and CLAUDE.md's cost rule for stages 3-5 binds hardest here:
one BOUNDED call per persona, through `run_structured_call`, never an agent loop
and never `claude_agent_sdk.query` directly (`tests/test_permission_discipline.py`
asserts `query` appears in exactly one module).

The `cost_ledger` row is written BEFORE each call, following WR-05 and
`generation/qa_gates.py:943-953`: a call that crashed still consumed tokens, and
a ledger written afterwards misses precisely those -- which is REQ-009's
rolling-sum breaker authorising spend it has no record of.

`SANDBOX_LLM_COST_USD` is `[ASSUMED]`, extrapolated from `qa_gates.py`'s measured
Haiku figures. NO PERSONA CALL HAS EVER BEEN MADE IN THIS CODEBASE. Measure the
real per-call figure on the first live run and replace this constant with it; do
not carry the estimate forward as though it were measured.
"""

from __future__ import annotations

import dataclasses
import json
import pathlib
from decimal import Decimal
from typing import Any, Callable, Literal, Sequence

from pydantic import BaseModel, Field

from sandbox.personas import PERSONA_SET_VERSION, PersonaRecord

#: The one value `sandbox_verdicts.provenance` may hold.
#:
#: Restated in `tests/test_sandbox_writer.py` rather than imported from here:
#: a scan that takes its forbidden list FROM the thing it scans can be disarmed
#: by editing the thing it scans.
SANDBOX_PROVENANCE = "sandbox"

#: The verdict vocabulary, matching migration 018's named CHECK constraint.
#: Two values, because D-61 leaves the sandbox no third thing it could do.
VERDICT_VOCABULARY: tuple[str, ...] = ("reject", "accept")

#: CLAUDE.md's locked assignment: Haiku 4.5 for all classification and simulated
#: response. Not a tuning knob -- changing it is changing a project decision.
SANDBOX_MODEL = "claude-haiku-4-5"

#: Per-call ceiling (REQ-009's per-query half). Lower than `GATE_MAX_BUDGET_USD`
#: because this call is text-in/text-out against one image and there are fifteen
#: to twenty of them per post rather than two.
SANDBOX_MAX_BUDGET_USD = 0.10

#: `[ASSUMED]`, see the module docstring. Ledgered per call.
SANDBOX_LLM_COST_USD = "0.0020"

#: `agents.hypotheses.AgentRole` is a CLOSED seven-value Literal and Phase 8 adds
#: no eighth value to it. The sandbox's calls are ledgered under the existing
#: role whose work they most resemble -- judging whether a rendered creative
#: lands -- rather than widening a roster that four other subsystems key off.
SANDBOX_AGENT_ROLE = "art_director"

_SYSTEM_PROMPT = (
    "You are simulating ONE member of a social media audience, described only "
    "by the aggregate attributes given below. You are scrolling a feed and this "
    "post appears.\n\n"
    "Answer as that person would: would you stop, or would you keep scrolling? "
    "Do not evaluate the post as a marketer, a critic or an assistant. Do not "
    "give advice. Do not be generous -- most posts are scrolled past.\n\n"
    "Your answer is a PREDICTION about a simulated reaction. It is not a "
    "measurement, and nothing downstream will treat it as one."
)


@dataclasses.dataclass(frozen=True)
class SandboxVerdict:
    """
    One persona's judgement of one variant.

    `persona_ordinal` is that persona's index in the panel it was drawn from.
    The AGGREGATE row -- the panel's combined judgement, Plan 08-05's work --
    is the one with a NULL ordinal in the table, so a reader summing scores
    cannot double-count the panel by including its own summary.
    """

    persona_ordinal: int
    verdict: str
    rank_score: float
    detail: dict[str, Any]


class PersonaJudgment(BaseModel):
    """The schema the bounded call must answer in. REQ-030: never free text."""

    verdict: Literal["reject", "accept"]
    rank_score: float = Field(
        ge=0.0,
        le=1.0,
        description="How strongly this persona would engage. 0 is scrolls past.",
    )
    reason: str = Field(
        description="One sentence, in this persona's own terms, not a critique."
    )


def persona_prompt(persona: PersonaRecord) -> str:
    """
    The variable half of the call, built from the record's closed values ONLY.

    This function is where an identifying attribute would leak even though
    `PersonaRecord` has no field for one: a prompt assembled from anything but
    the record's own `Literal` members could carry scraped text into the call.
    Every interpolated value below is a member of a closed vocabulary declared
    in `sandbox/personas.py`, which is what makes that impossible rather than
    merely unintended.

    Static content first, variable content last (CLAUDE.md), so prompt caching
    actually helps across fifteen to twenty calls that differ in four words.
    """
    return (
        "This is the audience member you are simulating.\n"
        f"  age bracket: {persona.age_bracket}\n"
        f"  main stated interest: {persona.interest}\n"
        f"  typical engagement level: {persona.engagement_bucket}\n"
        f"  attention when scrolling: {persona.attention}\n"
    )


def _default_judge(
    rendered_path: pathlib.Path, *, prompt: str, schema: type[BaseModel]
) -> BaseModel:
    """
    One bounded, schema-constrained Haiku 4.5 call. NOT an agent loop.

    Goes through `orchestrator.agent_stage.run_structured_call`, never the SDK's
    `query`, for the reason `generation/qa_gates._default_classifier` gives at
    length: `tests/test_permission_discipline.py` asserts `query` appears in
    exactly one module, and that is what makes "every query carries a budget and
    a schema" checkable rather than claimed.

    It RAISES on a failed call. A sandbox that quietly returns "fine" when the
    model never answered would write a verdict nobody produced, into the one
    table whose entire purpose is to be honest about where its numbers came
    from.
    """
    from orchestrator.agent_stage import run_structured_call

    return run_structured_call(
        f"Look at the post image at {rendered_path}. Then answer.",
        schema,
        system_prompt=prompt,
        model=SANDBOX_MODEL,
        max_budget_usd=SANDBOX_MAX_BUDGET_USD,
    )


def _record_llm_cost(conn: Any, asset_id: int | None, ref: str) -> None:
    """Write the REQ-009 ledger row for one persona's model call."""
    if conn is None or asset_id is None:
        return
    conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, %s, %s, %s, %s, %s)",
        (
            asset_id,
            SANDBOX_AGENT_ROLE,
            "anthropic",
            "llm",
            Decimal(SANDBOX_LLM_COST_USD),
            ref,
        ),
    )


def _store_verdict(
    conn: Any,
    content_variant_id: int,
    verdict: SandboxVerdict,
) -> None:
    """
    THE ONE PLACE a `sandbox_verdicts` row is written.

    `provenance` is passed explicitly on every call. The column has no DEFAULT
    (migration 018) precisely so that this cannot become implicit later.
    """
    conn.execute(
        "INSERT INTO sandbox_verdicts "
        "(content_variant_id, persona_version, persona_ordinal, verdict, "
        " rank_score, provenance, detail_json) "
        "VALUES (%s, %s, %s, %s, %s, %s, %s)",
        (
            content_variant_id,
            PERSONA_SET_VERSION,
            verdict.persona_ordinal,
            verdict.verdict,
            verdict.rank_score,
            SANDBOX_PROVENANCE,
            json.dumps(verdict.detail),
        ),
    )


def run_sandbox(
    content_variant_id: int,
    rendered_path: pathlib.Path,
    personas: Sequence[PersonaRecord],
    *,
    conn: Any,
    asset_id: int | None,
    classifier: Callable[..., Any] | None = None,
) -> list[SandboxVerdict]:
    """
    Ask each persona about one rendered variant; persist each answer as it comes.

    Persisted PER PERSONA rather than in one batch at the end, and that is a
    correctness property rather than a style: a panel of twenty that dies on the
    eighteenth call must not lose the seventeen judgements already paid for.

    An empty panel writes nothing and returns nothing. That is the honest
    behaviour for a stage whose real panel (15-20 personas from aggregate
    fixture data, D-62) is Plan 08-03's deliverable -- an absent verdict is
    visibly absent, whereas a manufactured one would be indistinguishable from a
    real judgement.

    Raises whatever the call raises. The sandbox is advisory about CONTENT, not
    about its own failures: a call that never answered is an error, and the
    caller decides what to do about it.
    """
    judge = classifier or _default_judge
    produced: list[SandboxVerdict] = []

    for ordinal, persona in enumerate(personas):
        # BEFORE the call, not after (WR-05). A call which crashed still
        # consumed tokens, and a ledger written afterwards misses precisely
        # those -- at fifteen to twenty calls per post, that is the largest
        # unrecorded spend surface in the system.
        _record_llm_cost(conn, asset_id, f"sandbox:{content_variant_id}:{ordinal}")

        answer = judge(
            rendered_path,
            prompt=f"{_SYSTEM_PROMPT}\n\n{persona_prompt(persona)}",
            schema=PersonaJudgment,
        )

        verdict = SandboxVerdict(
            persona_ordinal=ordinal,
            verdict=answer.verdict,
            rank_score=answer.rank_score,
            detail={
                "reason": answer.reason,
                "model": SANDBOX_MODEL,
                "persona": dataclasses.asdict(persona),
            },
        )
        _store_verdict(conn, content_variant_id, verdict)
        produced.append(verdict)

    return produced
