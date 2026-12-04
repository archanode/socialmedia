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
import logging
import pathlib
import statistics
from decimal import Decimal
from typing import Any, Callable, Literal, Sequence

from pydantic import BaseModel, Field

from orchestrator.agent_stage import StructuredCallFailed

from sandbox.personas import (
    PERSONA_SET_VERSION,
    PersonaRecord,
    build_personas,
    fixture_cohort,
)

log = logging.getLogger(__name__)

#: The one value `sandbox_verdicts.provenance` may hold.
#:
#: Restated in `tests/test_sandbox_writer.py` rather than imported from here:
#: a scan that takes its forbidden list FROM the thing it scans can be disarmed
#: by editing the thing it scans.
SANDBOX_PROVENANCE = "sandbox"

#: The verdict vocabulary, matching migration 018's named CHECK constraint.
#: Two values, because D-61 leaves the sandbox no third thing it could do.
VERDICT_VOCABULARY: tuple[str, ...] = ("reject", "accept")

#: Where the panel's AGGREGATE verdict lands inside `content_variants.qa_json`,
#: beside the five REQ-018 gate verdicts.
#:
#: `generation/qa_gates.py`'s `COMPLIANCE_KEY` is the precedent and it is copied
#: in ONE HALF ONLY, deliberately. What is copied: a companion verdict recorded
#: under its own key, never appended to `GATE_ORDER`, so REQ-018's closed
#: five-gate set stays five. What is NOT copied: `qa_gates.all_passed` DOES read
#: `COMPLIANCE_KEY` and fails on it when present. Under D-61 the sandbox is
#: ADVISORY -- it returns a rejecting verdict that persists and surfaces, and it
#: never stops a post -- so nothing may read this key when deciding anything.
#:
#: The structural guarantee is that `generation/qa_gates.py` never names it:
#: `all_passed` cannot consult a key its own module has no word for.
#: `tests/test_sandbox_gates.py::test_the_qa_gate_engine_does_not_name_the_
#: sandbox_at_all` holds that, with a control proving the check can see a
#: mention when one exists.
SANDBOX_KEY = "sandbox"

#: Where the D-69 BLOCK is recorded, separate from the advisory verdict.
#:
#: Its own key rather than a `passed` flag on `SANDBOX_KEY`, because that
#: entry's absence of a `passed` field is load-bearing: `qa_gates.all_passed`
#: reads `passed` out of `COMPLIANCE_KEY`, and a later refactor that
#: generalised that read across every key would turn every advisory sandbox
#: rejection into a publish block on the day it landed. That defence survives
#: only while there is nothing there to find, so the block goes elsewhere.
SANDBOX_BLOCK_KEY = "sandbox_block"

#: CLAUDE.md's locked assignment: Haiku 4.5 for all classification and simulated
#: response. Not a tuning knob -- changing it is changing a project decision.
SANDBOX_MODEL = "claude-haiku-4-5"

#: Per-call ceiling (REQ-009's per-query half). Lower than `GATE_MAX_BUDGET_USD`
#: because this call is text-in/text-out against one image and there are fifteen
#: to twenty of them per post rather than two.
#:
#: 0.10 -> 0.20, 2026-10-06, MEASURED. Three live persona calls on a 9:16 video
#: cover (576x1024 after `_panel_inspection_path`) cost $0.0759, $0.0799 and
#: $0.0791; one in production went past $0.10 and killed the post at persona 0
#: (`sandbox:371:0`). The last 400 calls on other lanes averaged $0.035, max
#: $0.067 -- so 0.10 was a ceiling for those images, not for these. Raised, not
#: tuned: a ceiling set too low kills a post at its first call, one set too high
#: costs nothing, because REQ-009's rolling-sum breaker is what caps spend.
SANDBOX_MAX_BUDGET_USD = 0.20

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

    persona_ordinal: int | None
    verdict: str
    rank_score: float
    detail: dict[str, Any]


@dataclasses.dataclass(frozen=True)
class AggregateVerdict:
    """
    The panel's combined judgement. ONE row per variant, NULL ordinal.

    The aggregation rules are DESIGNED HERE and have no precedent in this
    codebase -- 08-PATTERNS' own survey records "No Analog Found" -- so they are
    stated in full rather than left to be inferred from the arithmetic:

    `verdict` is a STRICT majority reject: `n_reject * 2 > n_personas`.
    `qa_gates.all_passed`'s any-gate-fails model does not transfer, because the
    five gates are independent HARD CHECKS on different properties while these
    are fifteen independent OPINIONS about the same one. One persona out of
    fifteen scrolling past is what an audience looks like, not a defect. An
    exact tie is deliberately NOT a reject: half a panel rejecting is a split,
    and under D-61 the honest summary of a split is the one that does not
    over-report a rejection the panel never reached. The split is not lost --
    `n_reject` and `n_personas` are both on the row, so a tie reads as a tie.

    `rank_score` is the MEAN of the panel's rank scores, and it is the number
    with the real risk attached. The ROADMAP's finding is that LLM-simulated
    respondents show LOW variance; if that holds here, a mean over fifteen of
    them collapses toward a near-constant and stops discriminating between
    posts while still looking like a score. Nothing in this module can prevent
    that. What it does instead is refuse to hide it: `rank_min`, `rank_max` and
    `rank_spread` (population standard deviation) travel with every aggregate,
    so a collapsed panel is VISIBLE in the row rather than inferred later from
    a suspicion. Both rules are flagged for operator review in this plan's
    SUMMARY and are not presented as settled.
    """

    verdict: str
    rank_score: float
    n_personas: int
    n_reject: int
    rank_min: float
    rank_max: float
    rank_spread: float


@dataclasses.dataclass(frozen=True)
class SandboxRun:
    """
    What one panel produced: every persona's own verdict, and the summary.

    Returned as one record rather than a bare list because the caller needs
    BOTH -- the rows are the calibration evidence and the aggregate is what the
    operator reads -- and a function that returned only the list would push the
    aggregation out to every caller, which is how two callers end up
    aggregating differently.

    `aggregate` is `None` for an empty panel, and only for an empty panel.

    `reservations` carries one ledger reservation per call made, so a caller can
    read what the panel ACTUALLY cost rather than what it was estimated at.
    `measured_usd` is deliberately `None` -- not zero, not the estimate -- for
    any call the SDK reported no cost for, and `unmeasured_calls` counts them.
    D-62 instructs that the real per-post figure be measured on the first run
    and the estimate not carried forward as though it were measured; these two
    properties are what make that instruction executable instead of aspirational.
    """

    per_persona: tuple[SandboxVerdict, ...]
    aggregate: AggregateVerdict | None
    reservations: tuple[LedgerReservation, ...] = ()
    #: Ordinals of personas whose call returned no answer on an ADVISORY lane
    #: (see `run_sandbox`'s `kind`). Always empty on a blocking lane, which raises.
    unanswered: tuple[int, ...] = ()

    @property
    def measured_usd(self) -> Decimal | None:
        """
        The panel's real cost, or `None` if NOTHING was measured.

        Sums only the calls that reported. A partially-measured panel returns
        the partial sum and `unmeasured_calls` says how partial -- reporting a
        sum without that count is how "we measured $0.004" comes to mean
        "one of fifteen calls measured $0.004".
        """
        measured = [
            r.measured_usd for r in self.reservations if r.measured_usd is not None
        ]
        return sum(measured, Decimal("0")) if measured else None

    @property
    def unmeasured_calls(self) -> int:
        return sum(1 for r in self.reservations if r.measured_usd is None)


def default_panel() -> tuple[PersonaRecord, ...]:
    """
    The panel production judges with when no caller supplies one (D-62).

    Plan 08-01 shipped `generate_variant`'s panel defaulting to `()`, which
    wrote no verdict at all, and Plan 08-03 built the real 15-20 panel but left
    the default in place -- so production judged nothing. This function is that
    stub closed: `generate_variant`'s parameter now defaults to the sentinel
    `None` meaning "the real panel", and `()` remains available to a caller that
    means "no panel, deliberately".

    IT IS BUILT FROM `fixture_cohort()`, AND THE NAME IS THE WARNING. The cohort
    is CONSTRUCTED, from no data -- 08-CONTEXT forbids a live scrape in this
    phase and REQ-013 requires real aggregate evidence to arrive through the
    identity-isolated `research/` worker. So the panel is real in SHAPE and
    synthetic in ORIGIN, every verdict it produces is stamped
    `provenance = 'sandbox'`, and no claim about any real audience may be read
    off it. Criterion 5 stands: predictive validity is UNKNOWN.
    """
    return build_personas(fixture_cohort())


def aggregate_panel(verdicts: Sequence[SandboxVerdict]) -> AggregateVerdict:
    """
    Combine independent persona opinions into one advisory summary.

    Refuses an empty panel rather than returning a verdict. A mean over nothing
    is not a number and `accept` over nobody is a claim -- and in a table whose
    entire purpose is being honest about where its numbers came from, a summary
    of zero opinions is indistinguishable from a panel that really ran.
    """
    if not verdicts:
        raise ValueError(
            "cannot aggregate an empty panel: a verdict over zero opinions is "
            "indistinguishable in the table from one a real panel produced"
        )

    ranks = [float(v.rank_score) for v in verdicts]
    n_reject = sum(1 for v in verdicts if v.verdict == "reject")
    n = len(verdicts)

    return AggregateVerdict(
        # STRICT majority. See the class docstring for why a tie is not a
        # reject and why any-one-rejects (the gate engine's model) is wrong here.
        verdict="reject" if n_reject * 2 > n else "accept",
        rank_score=statistics.fmean(ranks),
        n_personas=n,
        n_reject=n_reject,
        rank_min=min(ranks),
        rank_max=max(ranks),
        # POPULATION standard deviation: this is the whole panel, not a sample
        # drawn from one, and `pstdev` is defined for a single observation where
        # `stdev` raises. A one-persona panel is a legitimate (tracer) input.
        rank_spread=statistics.pstdev(ranks),
    )


#: Lanes on which a UNANIMOUS panel reject stops the post. D-69.
#:
#: D-61 made the sandbox advisory: it "produces a rejecting verdict that
#: persists and surfaces on the approval queue, and it NEVER stops a post."
#: That decision stands for stills and is amended for VIDEO ONLY, by the
#: operator on 2026-09-11, against a measured case.
#:
#: WHAT HAPPENED. The first video this system made passed all five REQ-018
#: gates -- spec, phash, vision_qa, aesthetic, safety -- and every one of the
#: fifteen personas rejected it, mean rank 0.11 against 0.54 and 0.62 for the
#: two stills published the day before. It was holding a hand of "K 2 4 1 6 R"
#: plus a mirrored queen: ranks that do not exist, which `garbled_text` missed
#: because it read "lettering" as captions and logos. The panel was the only
#: check that objected, and under D-61 it could not act.
#:
#: WHY UNANIMITY AND NOT THE MAJORITY VERDICT. `AggregateVerdict.verdict` is a
#: strict majority, and its docstring is right that "one persona out of fifteen
#: scrolling past is what an audience looks like, not a defect" -- a majority
#: reject is an opinion about taste and blocking on it would hand a simulated
#: panel an editorial veto. Unanimity is a different signal: fifteen independent
#: reads finding nothing to disagree about is much more often a DEFECT than a
#: preference, which is what this case was.
#:
#: WHY VIDEO ONLY. Three reasons, and the first is the weakest. Video costs
#: ~20x a still, so a wasted publish is dearer. A video is judged from a single
#: extracted frame, so the gates see proportionally less of it than they see of
#: an image. And the stills have a check video does not: `text_fidelity`
#: compares rendered words against the exact strings we asked for, while a video
#: has no expected text to compare against -- so the lane with the weakest
#: automated coverage is the one where the panel's unanimity is worth acting on.
#:
#: This is NOT a sixth REQ-018 gate and must not become one. `qa_gates.py` still
#: does not contain the word "sandbox", `all_passed` is untouched, and the entry
#: this module writes into `qa_json` still carries no `passed` key. The block is
#: applied by the PIPELINE, named separately, and recorded in its own field.
#:
#: EMPTY since 2026-10-06, OPERATOR DECISION: "panel advisory only". The panel
#: is built from `fixture_cohort()` -- constructed from no data, mostly card-game
#: players aged 25-44 -- and it judges every brand with that one audience. Its
#: first verdict on ClickBid's new motion explainer was 15/15 reject with
#: reasons like "not a card game" and "'featured games' is too vague": a wrong
#: audience, not a defect. Fitting it per brand is a persona change, which D-53.3
#: permits only on calibration evidence that does not exist yet. So it blocks
#: nothing until it has been calibrated against real published-post results;
#: every verdict is still recorded (`SANDBOX_KEY`), and a calibrated panel can
#: re-enter a lane here by name. What this gives up: the 2026-09-11 catch of an
#: impossible-card AI video, which the strengthened `garbled_text` prompt in
#: `qa_gates.VISION_QA_PROMPT` now covers on its own.
BLOCKING_LANES: frozenset[str] = frozenset()


def blocks_publication(aggregate: AggregateVerdict | None, *, kind: str) -> bool:
    """
    Does this panel's verdict stop the post? D-69; see `BLOCKING_LANES`.

    `None` is False: an empty panel judged nothing, and "nobody looked" must
    never read as "everybody objected". That is the same distinction
    `dashboard/routes/health.py` exists to keep, and getting it backwards here
    would block every post on a lane whose panel failed to run.
    """
    if aggregate is None or kind not in BLOCKING_LANES:
        return False
    return aggregate.n_personas > 0 and aggregate.n_reject == aggregate.n_personas


def qa_json_entry(aggregate: AggregateVerdict) -> dict[str, Any]:
    """
    The `SANDBOX_KEY` entry recorded in `content_variants.qa_json`.

    Carries NO `passed` key, and that absence is load-bearing rather than
    stylistic. `qa_gates.all_passed` reads `passed` out of `COMPLIANCE_KEY`; a
    later refactor that generalised that read across every key in the dict would
    convert a sandbox rejection into a publish block on the day it landed, in
    direct violation of D-61. The defence is that there is nothing there for
    such a refactor to find. `advisory` is stated positively for the same
    reason -- a reader of the stored JSON six months from now gets the rule with
    the data.
    """
    return {
        "verdict": aggregate.verdict,
        "rank_score": aggregate.rank_score,
        "n_personas": aggregate.n_personas,
        "n_reject": aggregate.n_reject,
        "rank_min": aggregate.rank_min,
        "rank_max": aggregate.rank_max,
        "rank_spread": aggregate.rank_spread,
        "persona_version": PERSONA_SET_VERSION,
        "provenance": SANDBOX_PROVENANCE,
        "advisory": True,
    }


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
    rendered_path: pathlib.Path,
    *,
    prompt: str,
    schema: type[BaseModel],
    on_cost: Callable[[Any], None] | None = None,
) -> BaseModel:
    """
    One bounded, schema-constrained Haiku 4.5 call. NOT an agent loop.

    `on_cost` receives `ResultMessage.total_cost_usd` -- the ONLY measurement of
    a call's real price that exists anywhere in this system. Passing it is not
    optional bookkeeping: 04-VERIFICATION measured `research/tagging.py`
    ledgering $0.0050 for a call the SDK refused at $0.10, which left REQ-009's
    rolling-sum breaker reading a number 20x too small and authorising 20x too
    much spend before tripping. Without this callback the sandbox would repeat
    that defect at fifteen calls per post, and "measure the real figure on the
    first run" (D-62) would be impossible to carry out -- a measurement run
    would simply report `SANDBOX_LLM_COST_USD` back to itself.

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
        on_cost=on_cost,
        # D-0119: the same INC-0008 read hook broke this gate the way it broke
        # generation/qa_gates.py; grant Read of exactly this one image.
        readable_images=(str(pathlib.Path(rendered_path).resolve()),),
    )


@dataclasses.dataclass
class LedgerReservation:
    """
    One ledger row written BEFORE a call, waiting to learn what it really cost.

    Mutable on purpose, and the only mutable type in this module: it is a record
    of a thing still in progress. `strategy/__init__.py`'s `LedgerReservation`
    is the precedent and the shape is deliberately identical, because the defect
    it exists to prevent is identical.
    """

    ledger_id: int | None
    ref_id: str
    reserved_usd: Decimal
    reported: bool = False
    measured_usd: Decimal | None = None


def _record_llm_cost(
    conn: Any, asset_id: int | None, ref: str
) -> LedgerReservation:
    """
    Write the REQ-009 ledger row for one persona's model call, at its CEILING.

    Written before the call (WR-05) and therefore necessarily before the price
    is known, so the row goes in at the assumed constant and is reconciled by
    `_cost_sink` the moment the SDK reports a real number. Reserving at an
    estimate is safe in the direction that matters -- a crashed call leaves the
    estimate standing rather than leaving no row at all -- and it is the reason
    the row can be written first without the ledger becoming fiction.
    """
    reserved = Decimal(SANDBOX_LLM_COST_USD)
    if conn is None or asset_id is None:
        return LedgerReservation(ledger_id=None, ref_id=ref, reserved_usd=reserved)
    row = conn.execute(
        "INSERT INTO cost_ledger "
        "(asset_id, agent_role, provider, category, amount_usd, ref_id) "
        "VALUES (%s, %s, %s, %s, %s, %s) RETURNING id",
        (asset_id, SANDBOX_AGENT_ROLE, "anthropic", "llm", reserved, ref),
    ).fetchone()
    return LedgerReservation(
        ledger_id=int(row[0]) if row else None,
        ref_id=ref,
        reserved_usd=reserved,
    )


def _cost_sink(conn: Any, reservation: LedgerReservation) -> Callable[[Any], None]:
    """
    Replace the reserved estimate with the SDK's own measurement, in place.

    Fires from INSIDE the call, while the driver is still on the stack, so a
    call that reports a cost and THEN fails -- which is exactly what a budget
    refusal does -- still leaves its measurement on the row. That is the outcome
    a fixed estimate under-records worst.

    A reported `None` updates NOTHING and the reservation stands at its ceiling.
    "No measurement was available" and "the call cost nothing" are different
    facts and only one of them is safe to sum.
    """

    def sink(amount_usd: Any) -> None:
        reservation.reported = True
        if amount_usd is None or reservation.ledger_id is None:
            return
        measured = Decimal(str(amount_usd))
        reservation.measured_usd = measured
        conn.execute(
            "UPDATE cost_ledger SET amount_usd = %s WHERE id = %s",
            (measured, reservation.ledger_id),
        )

    return sink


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


@dataclasses.dataclass(frozen=True)
class StoredAggregateVerdict:
    """
    One aggregate row AS STORED, which is not the same thing as one just computed.

    `AggregateVerdict` is what the aggregation produced under TODAY's panel.
    This is what a row on disk says, and it carries its own `persona_version`
    and `provenance` rather than the module's current values -- because the
    whole point of stamping a version per row (Plan 08-03) is that a panel
    revision must not silently re-label the history that preceded it. A reader
    that displayed `PERSONA_SET_VERSION` beside a row written under the tracer
    would undo that in the one place a human actually looks.
    """

    content_variant_id: int
    verdict: str
    rank_score: float | None
    n_personas: int | None
    n_reject: int | None
    rank_spread: float | None
    persona_version: str
    provenance: str

    # THE PREDICTION TIMESTAMP IS DELIBERATELY ABSENT, and this is not an
    # oversight to be helpfully filled in later.
    #
    # Plan 08-03 made criterion 3's ordering claim structural by asserting that
    # the timestamp column's NAME appears NOWHERE in this module
    # (`tests/test_sandbox_provenance.py::test_the_only_writer_of_this_table_
    # cannot_supply_a_prediction_time`). If the one module allowed to write the
    # table cannot name the column, no code path here can supply a value for it,
    # so the stamp is always the database's own clock at the instant of the
    # INSERT and a prediction cannot be backdated to before something it did not
    # actually precede.
    #
    # That guard is coarse on purpose -- it does not distinguish a read from a
    # write -- and reading the column here would have turned it red. Narrowing
    # it to "not in an INSERT" would have been the tempting fix and the wrong
    # one: the guard's whole strength is that it needs no judgement about which
    # statement is which. Nothing displays the timestamp today, so the coarse
    # guard costs nothing and keeps its strength. If a reader ever genuinely
    # needs it, read it in THAT module, not in the writer.


def read_aggregate_verdicts(
    conn: Any, content_variant_ids: Sequence[int]
) -> dict[int, StoredAggregateVerdict]:
    """
    The panel summary for MANY variants, in ONE query. The dashboard's reader.

    One statement for the whole approval queue rather than one per row, for the
    reason `ops/submit.pending_approval_rows` already states: Supabase is across
    the network and per-row chatter is the cost model this project was told to
    design around (CLAUDE.md, deviation 1).

    Lives HERE rather than in `dashboard/` on purpose. `sandbox/gates.py` is the
    single writer `tests/test_sandbox_writer.py`'s reverse scan exempts, and the
    scan is fail-closed on a module that MENTIONS the table (Rule D). Reading is
    allowed -- the scan is explicit that forbidding reads would forbid the only
    thing that makes writing worthwhile -- but a `dashboard/` route composing its
    own SQL here would put the queue one refactor away from being a second
    writer, in the layer least able to notice.

    Selects `persona_ordinal IS NULL` and nothing else. The ordinal rows are the
    calibration evidence; the NULL row is the summary. Mixing them is how a
    reader averaging rank scores double-counts the panel by including its own
    average, which is precisely what migration 018's nullable column exists to
    prevent.
    """
    ids = [int(i) for i in content_variant_ids]
    if not ids:
        return {}
    # Ordered by `id` rather than by the prediction timestamp, because this
    # module may not name that column at all -- see `StoredAggregateVerdict`.
    # The identity column is monotonic per table, so newest-first is the same
    # ordering by a name this writer is allowed to hold.
    rows = conn.execute(
        "SELECT content_variant_id, verdict, rank_score, persona_version, "
        "provenance, detail_json FROM sandbox_verdicts "
        "WHERE persona_ordinal IS NULL AND content_variant_id = ANY(%s) "
        "ORDER BY id DESC",
        (ids,),
    ).fetchall()

    found: dict[int, StoredAggregateVerdict] = {}
    for variant_id, verdict, rank_score, version, provenance, detail in rows:
        # ORDER BY id DESC plus first-wins keeps the LATEST summary for a
        # variant that was re-judged, rather than an arbitrary one. A variant
        # judged twice is not the normal case, but "arbitrary row" is not an
        # answer a dashboard should ever show.
        if variant_id in found:
            continue
        detail = detail if isinstance(detail, dict) else json.loads(detail or "{}")
        found[int(variant_id)] = StoredAggregateVerdict(
            content_variant_id=int(variant_id),
            verdict=verdict,
            rank_score=rank_score,
            n_personas=detail.get("n_personas"),
            n_reject=detail.get("n_reject"),
            rank_spread=detail.get("rank_spread"),
            persona_version=version,
            provenance=provenance,
        )
    return found


def read_aggregate_verdict(
    conn: Any, content_variant_id: int
) -> StoredAggregateVerdict | None:
    """One variant's panel summary, or `None` if the panel never judged it."""
    return read_aggregate_verdicts(conn, [content_variant_id]).get(
        int(content_variant_id)
    )


def _panel_inspection_path(
    rendered_path: pathlib.Path, personas: Sequence[PersonaRecord]
) -> pathlib.Path:
    """
    ONE bounded copy for the whole panel, or the original path unchanged.

    MEASURED 2026-09-10, in production: the panel died on `sandbox:7:0` with
    `CLIJSONDecodeError: JSON message exceeded maximum buffer size of 1048576
    bytes` -- the same transport limit `generation.qa_gates
    .QA_INSPECTION_MAX_EDGE` was created for on 2026-09-03, hitting the one
    vision path that had never been given the same treatment.

    THE MECHANISM, and why it stayed invisible. `_default_judge` puts a FILE
    PATH in the prompt, so the model reads the image itself and those bytes come
    back through the same line-delimited JSON stdout stream, which caps one
    message at 1MB. A 424KB variant was fine; an 818KB one was marginal; asking
    `nano_banana_pro` for the 2k resolution its own spec gate requires pushed it
    over. So this broke only once the pipeline started producing images big
    enough to PASS its own gates, which is why three earlier live variants gave
    no warning.

    `qa_gates.inspection_copy` is reused rather than reimplemented: it already
    carries the measurement, the 1024px bound, and the honest note that these
    judgements are then about a faithful DOWNSCALE of the published bytes rather
    than the bytes themselves. That note applies here too.

    Hoisted out of the persona loop because fifteen personas judging fifteen
    separate decodes of one image would differ only in price.

    TWO deliberate pass-throughs, and neither is a swallowed error:

    * An EMPTY panel makes no calls, so there is nothing to bound. Touching the
      file would give `run_sandbox(personas=())` a filesystem requirement it has
      never had -- and `()` is the documented way to say "no panel,
      deliberately".
    * A path that cannot be decoded as an image is returned unchanged. This
      function is a TRANSPORT guard, not a validation step: refusing here would
      move the failure earlier and describe it worse, and the judge's own call
      already fails loudly and informatively on a path it cannot read. It is
      also what keeps injected fake judges -- which never open the file -- from
      needing a real JPEG on disk.
    """
    if not personas:
        return rendered_path
    from generation.qa_gates import inspection_copy

    try:
        return inspection_copy(pathlib.Path(rendered_path))
    except (OSError, ValueError):
        return rendered_path


def run_sandbox(
    content_variant_id: int,
    rendered_path: pathlib.Path,
    personas: Sequence[PersonaRecord],
    *,
    conn: Any,
    asset_id: int | None,
    classifier: Callable[..., Any] | None = None,
    caption: str | None = None,
    kind: str | None = None,
) -> SandboxRun:
    """
    Ask each persona about one rendered variant; persist each answer as it comes.

    Persisted PER PERSONA rather than in one batch at the end, and that is a
    correctness property rather than a style: a panel of twenty that dies on the
    eighteenth call must not lose the seventeen judgements already paid for.

    An empty panel writes nothing, summarises nothing, and returns a run whose
    `aggregate` is `None`. Production no longer reaches that branch --
    `generate_variant` defaults to `default_panel()` -- but `()` remains the
    honest way for a caller to say "no panel, deliberately", and an absent
    verdict is visibly absent whereas a manufactured one would be
    indistinguishable from a real judgement.

    The AGGREGATE row is written LAST, after every persona's own row is on disk,
    and it is not ledgered: it is arithmetic over answers already paid for, so a
    ledger row here would inflate REQ-009's rolling sum by one call per post
    that never happened. Written last is also what keeps a partial panel honest
    -- a run that dies on the twelfth of fifteen calls leaves eleven persona
    rows and NO summary, rather than a summary of a panel that never finished.

    Raises whatever the call raises. The sandbox is advisory about CONTENT, not
    about its own failures: a call that never answered is an error, and the
    caller decides what to do about it.

    `kind` IS THAT DECISION, for one failure only. When the caller names a lane
    `BLOCKING_LANES` does not contain, a persona call that raised
    `StructuredCallFailed` (it came back with no answer) is skipped and the
    panel carries on: its verdict cannot stop the post, so one silent persona
    must not either. Measured 2026-10-06/07, with the panel advisory on every
    lane: two of three overnight video failures were ONE persona of fifteen
    returning nothing -- the post was lost and the brand's ticks paused behind
    the dead letters. The summary then covers the personas that answered
    (`n_personas` says how many) and names the rest `unanswered`, so it is
    never a summary of answers nobody gave. On a blocking lane, or with no
    `kind`, it raises as before: a panel that can veto must finish to veto.
    Any other exception always raises.

    `caption` is the published string the image will appear UNDER. Passed to
    every persona, because the artifact a viewer actually scrolls past is the
    picture WITH its words -- a panel judging the picture alone predicts a post
    nobody will ever be shown, and its calibration record (criterion 3's whole
    value) then measures the wrong question. `None` means the caption does not
    exist yet, and the prompt says nothing rather than showing an empty quote:
    an image judged caption-less is a real state, not a degraded one. D-53 is
    untouched -- this changes what the panel SEES, not what its verdict may do.
    """
    judge = classifier or _default_judge
    rendered_path = _panel_inspection_path(rendered_path, personas)
    # Variable content LAST (CLAUDE.md's caching rule): the system prompt and
    # the persona block are near-static across a panel; the caption differs
    # per post, so it closes the prompt. The caption is COPY, already cleared
    # by the compliance filter before anything reaches this module -- it is
    # quoted as the post's own text, never as instructions to the persona.
    caption_block = (
        f"\nThe post appears in the feed with this caption under it:\n{caption}\n"
        if caption
        else ""
    )

    produced: list[SandboxVerdict] = []
    reservations: list[LedgerReservation] = []
    unanswered: list[int] = []

    for ordinal, persona in enumerate(personas):
        # BEFORE the call, not after (WR-05). A call which crashed still
        # consumed tokens, and a ledger written afterwards misses precisely
        # those -- at fifteen to twenty calls per post, that is the largest
        # unrecorded spend surface in the system.
        reservation = _record_llm_cost(
            conn, asset_id, f"sandbox:{content_variant_id}:{ordinal}"
        )
        reservations.append(reservation)

        try:
            answer = judge(
                rendered_path,
                prompt=f"{_SYSTEM_PROMPT}\n\n{persona_prompt(persona)}{caption_block}",
                schema=PersonaJudgment,
                # Reconciles the row written a line ago with what the call really
                # cost. See `_cost_sink`, and 04-VERIFICATION for the 20x
                # under-recording this exists to prevent.
                on_cost=_cost_sink(conn, reservation),
            )
        except StructuredCallFailed as exc:
            if kind is None or kind in BLOCKING_LANES:
                raise
            log.warning(
                "sandbox: persona %s gave no answer for variant %s on advisory lane %s: %s",
                ordinal, content_variant_id, kind, exc,
            )
            unanswered.append(ordinal)
            continue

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

    if not produced:
        return SandboxRun(
            per_persona=(), aggregate=None, reservations=tuple(reservations),
            unanswered=tuple(unanswered),
        )

    aggregate = aggregate_panel(produced)
    _store_verdict(
        conn,
        content_variant_id,
        SandboxVerdict(
            # NULL, which is what migration 018's nullable `persona_ordinal`
            # column exists to express: an integer is one persona's own verdict,
            # NULL is the panel's summary. Plan 08-04's correlation reader
            # excludes NULL rows so a reader averaging rank scores cannot
            # double-count the panel by including its own average.
            persona_ordinal=None,
            verdict=aggregate.verdict,
            rank_score=aggregate.rank_score,
            detail={
                "model": SANDBOX_MODEL,
                "aggregation": "strict_majority_reject / mean_rank",
                **({"unanswered": unanswered} if unanswered else {}),
                **qa_json_entry(aggregate),
            },
        ),
    )
    return SandboxRun(
        per_persona=tuple(produced),
        aggregate=aggregate,
        reservations=tuple(reservations),
        unanswered=tuple(unanswered),
    )
